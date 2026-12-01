import json
import logging
import math
from datetime import timedelta

from sqlalchemy import and_, or_, select, update

from src.business.evaluation import (
    PreBlindFailure,
    evaluate_blind,
    prepare_evaluation,
    publish_forecast,
    blind_only_result,
)
from src.business.profile import PROFILE
from src.config.settings import ARTIFACTS, Session
from src.constants.workflow import Stage
from src.models.base import new_id, utcnow
from src.models.dataset import Dataset
from src.models.run import Run
from src.services import batches
from src.services.audit import record
from src.services.exports import result_keys
from src.utils.csv_data import render_csv

log = logging.getLogger(__name__)
LEASE = timedelta(minutes=10)
MAX_ATTEMPTS = 3

BLIND_AUDIT_KEYS = [
    "sample_id", "transect", "along_fence_m", "downwind_m", "depth_cm",
    "pred_mean_cm", "p95_low_cm", "p95_high_cm", "abs_error_cm", "within_95_interval",
]


def claim():
    expired = utcnow() - LEASE
    stale = and_(Run.status == Stage.RUNNING.value, Run.started_at < expired)
    available = or_(Run.status == Stage.QUEUED.value, stale)
    with Session.begin() as db:
        exhausted = db.scalars(select(Run).where(stale, Run.attempts >= MAX_ATTEMPTS).with_for_update(skip_locked=True))
        for run in exhausted:
            run.status = Stage.FAILED.value
            run.error = "后台任务多次中断。盲测读数已取的计算单可通过恢复接口续评原方案，或联系值班员。"
            run.finished_at = utcnow()
            record(db, "worker", "run_failed", run.id)
        run = db.scalar(
            select(Run).where(available, Run.attempts < MAX_ATTEMPTS)
            .order_by(Run.created_at, Run.id).limit(1).with_for_update(skip_locked=True)
        )
        if run is None:
            return None
        run.status = Stage.RUNNING.value
        run.lease = new_id()
        run.started_at = utcnow()
        run.attempts += 1
        dataset = db.get(Dataset, run.dataset_id)
        return run.id, run.lease, run.parameter, dataset.rows, run.scheme


def verify_result(result):
    if not result["rows"]:
        raise ValueError("当前参数没有得到可交接的结果。请检查数据并调整参数。")
    samples = set()
    chart = PROFILE["chart"]["key"]
    for row in result["rows"]:
        if not set(result_keys()).issubset(row) or row["sample_id"] in samples:
            raise ValueError("算法结果包含重复样本或缺少导出列。")
        if not isinstance(row[chart], (float, int)) or not math.isfinite(row[chart]):
            raise ValueError("算法结果包含无效的图表数值。")
        samples.add(row["sample_id"])
    json.dumps(result, ensure_ascii=False, allow_nan=False)
    return result


def _write_artifact(artifact: str, text: str):
    path = ARTIFACTS / artifact
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return path


def execute(job):
    run_id, lease, parameter, rows, scheme_key = job
    artifact = None
    try:
        # 阶段一：口径校验 + 仅用拟合样线建模（不读取盲测读数）。
        try:
            prepared = prepare_evaluation(rows, parameter, scheme_key)
        except PreBlindFailure as exc:
            message = str(exc) or "输入口径或拟合条件不成立。"
            log.info("Run %s 在读盲测读数前失败：%s", run_id, message)
            batches.fail_before_read(run_id, lease, message)
            return

        # 提交点：此后盲测读数将被消费，批次进入 opened，只能恢复原方案。
        if not batches.mark_blind_opened(run_id, lease):
            log.warning("Run %s 租约已失效，放弃本次执行。", run_id)
            return

        # 阶段二：读取盲测读数、裁决门槛。未过线也是完整评测结果。
        try:
            gate, blind_rows = evaluate_blind(prepared)
            if gate["passed"]:
                result = publish_forecast(prepared, gate)
                verify_result(result)
                artifact = f"{run_id}-{lease}.csv"
                _write_artifact(
                    artifact, "\ufeff" + render_csv(result["rows"], result_keys(), protect=True),
                )
                gate_passed = True
            else:
                result = blind_only_result(prepared, gate, blind_rows)
                artifact = f"{run_id}-{lease}-blind.csv"
                _write_artifact(
                    artifact, "\ufeff" + render_csv(blind_rows, BLIND_AUDIT_KEYS, protect=True),
                )
                gate_passed = False
            json.dumps(result, ensure_ascii=False, allow_nan=False)
        except Exception:
            log.exception("Run %s 盲测评测中断", run_id)
            if artifact:
                (ARTIFACTS / artifact).unlink(missing_ok=True)
            batches.fail_after_open(
                run_id, lease,
                "盲测读数已取，评测过程中断。可恢复本计算单，系统将沿用原方案继续评测。",
            )
            return
    except Exception:
        log.exception("Run %s 执行异常", run_id)
        batches.fail_after_open(
            run_id, lease, "计算或导出失败，评测中断；可恢复本计算单沿用原方案重试。",
        )
        return

    committed = batches.complete_ticket(run_id, lease, result, artifact, gate_passed)
    if not committed:
        log.warning("Run %s 完成但租约已失效，清理产物 %s", run_id, artifact)
        if artifact:
            (ARTIFACTS / artifact).unlink(missing_ok=True)
