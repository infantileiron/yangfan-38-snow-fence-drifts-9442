"""观测批次的盲测台账与方案选定服务。

核心不变量：

* 批次身份是与文件名、行序无关的内容指纹（``digest(dataset.rows)``）。
* 同一批次同时只允许一张在途盲测票；并发送审靠 ``blind_batches.batch_key``
  唯一约束 + 行锁裁决，败者收到 409（「只接一份」）。
* 读数前失败：台账回到 ``open`` 并清空活动票，允许换方案重新送审。
* 读数后中断：台账停在 ``opened``，只能恢复原计算单续评原方案；
  新方案送审一律 409。
* 评测终结（过线或未过线）：台账进入 ``consumed``，盲测机会用尽，
  但计算单结果始终可查询。
"""
import logging

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from src.business.schemes import compare_schemes, get_scheme
from src.business.survey import map_points
from src.config.settings import Session
from src.models.base import utcnow
from src.models.batch import (
    BATCH_CONSUMED,
    BATCH_OPEN,
    BATCH_OPENED,
    BATCH_RESERVED,
    BlindBatch,
)
from src.models.run import Run
from src.schemas.resources import batch_view
from src.services import datasets
from src.services.audit import record
from src.utils.csv_data import digest
from src.utils.db_retry import run_with_retry

log = logging.getLogger(__name__)


def key_of(dataset) -> str:
    return digest(dataset.rows)


def get_batch(db, batch_key: str):
    return db.scalar(select(BlindBatch).where(BlindBatch.batch_key == batch_key))


def get_for_dataset(db, dataset_id: str):
    dataset = datasets.require(db, dataset_id)
    return dataset, get_batch(db, key_of(dataset))


def status_for_dataset(dataset_id: str):
    with Session() as db:
        dataset = datasets.require(db, dataset_id)
        batch = get_batch(db, key_of(dataset))
        if batch is None:
            return {
                "batch_key": key_of(dataset),
                "dataset_id": dataset.id,
                "state": BATCH_OPEN,
                "registered": False,
                "selected_scheme": None,
                "scheme": None,
                "active_run_id": None,
                "blind_tickets": 0,
                "released_count": 0,
                "gate_passed": None,
            }
        return {**batch_view(batch), "registered": True}


def comparison_for_dataset(dataset_id: str):
    with Session() as db:
        dataset = datasets.require(db, dataset_id)
        try:
            training, holdout, candidates = map_points(dataset.rows)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        comparison = compare_schemes(training)
        return {
            "dataset_id": dataset.id,
            "batch_key": key_of(dataset),
            "fit_points": len(training),
            "fit_transects": sorted({row["transect"] for row in training}),
            "blind_points": len(holdout),
            "candidate_points": len(candidates),
            "selection_rule": "仅用拟合样线做留整条样线交叉验证，按平均 MAE 排序；盲测样线不参与比较。",
            **comparison,
        }


def select_scheme(dataset_id: str, scheme_key: str, actor: str):
    scheme = get_scheme(scheme_key)  # 未知方案抛 ValueError，由路由转 422

    def persist():
        with Session.begin() as db:
            dataset = datasets.require(db, dataset_id)
            batch = get_batch(db, key_of(dataset))
            if batch is None:
                batch = BlindBatch(batch_key=key_of(dataset), dataset_id=dataset.id, state=BATCH_OPEN)
                db.add(batch)
                db.flush()
            if batch.state == BATCH_CONSUMED:
                raise HTTPException(409, "该批观测的唯一盲测机会已使用，方案选择已冻结。")
            if batch.state in (BATCH_RESERVED, BATCH_OPENED) and batch.active_run_id:
                run = db.get(Run, batch.active_run_id)
                raise HTTPException(
                    409,
                    f"盲测已送审（计算单 {batch.active_run_id}，方案「{batch.scheme}」，"
                    f"状态 {run.status if run else '?'}），方案已锁定，不能改选；请恢复原计算单或等待评测终结。",
                )
            batch.selected_scheme = scheme.key
            record(db, actor, "scheme_selected", dataset.id)
            return {**batch_view(batch), "scheme": scheme.view()}

    return run_with_retry(persist)


def resolve_scheme_key(db, dataset, requested: str | None) -> str:
    if requested:
        return get_scheme(requested).key
    batch = get_batch(db, key_of(dataset))
    if batch is not None and batch.selected_scheme:
        return get_scheme(batch.selected_scheme).key
    return get_scheme(None).key


def acquire_ticket(db, *, dataset, run_id: str, scheme_key: str) -> BlindBatch:
    """在提交事务内为批次受理一张盲测票，裁决并发与重复送审。"""
    batch_key = key_of(dataset)
    batch = db.scalar(
        select(BlindBatch).where(BlindBatch.batch_key == batch_key).with_for_update()
    )
    if batch is None:
        batch = BlindBatch(
            batch_key=batch_key,
            dataset_id=dataset.id,
            state=BATCH_RESERVED,
            selected_scheme=scheme_key,
            scheme=scheme_key,
            active_run_id=run_id,
            blind_tickets=1,
        )
        db.add(batch)
        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError:
            batch = db.scalar(
                select(BlindBatch).where(BlindBatch.batch_key == batch_key).with_for_update()
            )
            if batch is None:
                raise
        else:
            return batch

    if batch.state == BATCH_CONSUMED:
        raise HTTPException(
            409,
            f"同一批观测只有一次盲测机会；本批已由计算单 {batch.active_run_id} 完成评测"
            f"（{'过线' if batch.gate_passed else '未过线'}），评测结果可在该计算单查询，不能再次送审。",
        )
    if batch.state in (BATCH_RESERVED, BATCH_OPENED) and batch.active_run_id != run_id:
        raise HTTPException(
            409,
            f"同一批观测已有方案「{batch.scheme}」的盲测评测在途（计算单 {batch.active_run_id}，"
            f"台账状态 {batch.state}）；两份方案并发送审只接一份。"
            + ("读数已取，只能恢复原计算单继续原方案。" if batch.state == BATCH_OPENED else
               "若其在读取盲测读数前失败，批次名额会自动释放后再换方案。"),
        )
    if batch.state == BATCH_OPEN:
        # 上一张票在读数前失败并释放了名额：受理新方案。
        batch.state = BATCH_RESERVED
        batch.scheme = scheme_key
        batch.selected_scheme = scheme_key
        batch.active_run_id = run_id
        batch.blind_tickets += 1
    elif batch.active_run_id == run_id:
        # 同一计算单的重复受理（例如提交重试），幂等保持。
        batch.state = BATCH_RESERVED
        batch.scheme = scheme_key
    return batch


def mark_blind_opened(run_id: str, lease: str) -> bool:
    """持久化「盲测读数已取」提交点；返回 False 表示租约已失效。"""
    now = utcnow()
    with Session.begin() as db:
        change = db.execute(
            update(Run)
            .where(Run.id == run_id, Run.lease == lease, Run.status == "running")
            .values(blind_opened_at=now)
        )
        if not change.rowcount:
            return False
        db.execute(
            update(BlindBatch)
            .where(BlindBatch.active_run_id == run_id, BlindBatch.state.in_((BATCH_RESERVED, BATCH_OPENED)))
            .values(state=BATCH_OPENED, updated_at=now)
        )
        record(db, "worker", "blind_opened", run_id)
    return True


def fail_before_read(run_id: str, lease: str, message: str) -> bool:
    """读数前失败：计算单 failed，并释放批次盲测名额（可换方案）。"""
    now = utcnow()
    with Session.begin() as db:
        change = db.execute(
            update(Run)
            .where(Run.id == run_id, Run.lease == lease, Run.status == "running")
            .values(status="failed", error=message, finished_at=now)
        )
        if not change.rowcount:
            return False
        db.execute(
            update(BlindBatch)
            .where(BlindBatch.active_run_id == run_id, BlindBatch.state == BATCH_RESERVED)
            .values(
                state=BATCH_OPEN,
                active_run_id=None,
                released_count=BlindBatch.released_count + 1,
                updated_at=now,
            )
        )
        record(db, "worker", "run_failed", run_id)
        record(db, "worker", "blind_released", run_id)
    return True


def fail_after_open(run_id: str, lease: str, message: str) -> bool:
    """读数后失败/中断：计算单 failed，台账停在 opened，只能恢复原方案。"""
    now = utcnow()
    with Session.begin() as db:
        change = db.execute(
            update(Run)
            .where(Run.id == run_id, Run.lease == lease, Run.status == "running")
            .values(status="failed", error=message, finished_at=now)
        )
        if not change.rowcount:
            return False
        record(db, "worker", "run_failed", run_id)
        record(db, "worker", "blind_interrupted", run_id)
    return True


def complete_ticket(run_id: str, lease: str, result: dict, artifact: str | None, gate_passed: bool):
    """评测终结：写计算单结果并把台账置为 consumed（盲测机会用尽）。"""
    now = utcnow()
    with Session.begin() as db:
        change = db.execute(
            update(Run)
            .where(Run.id == run_id, Run.lease == lease, Run.status == "running")
            .values(
                status="succeeded",
                result=result,
                artifact=artifact,
                error=None,
                gate_passed=gate_passed,
                finished_at=now,
            )
        )
        if not change.rowcount:
            return False
        db.execute(
            update(BlindBatch)
            .where(BlindBatch.active_run_id == run_id)
            .values(state=BATCH_CONSUMED, gate_passed=gate_passed, updated_at=now)
        )
        record(db, "worker", "run_succeeded", run_id)
        record(db, "worker", "blind_gate_passed" if gate_passed else "blind_gate_failed", run_id)
    return True
