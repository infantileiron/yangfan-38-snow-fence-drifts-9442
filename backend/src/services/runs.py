import logging

from fastapi import HTTPException
from redis.exceptions import RedisError
from sqlalchemy import select

from src.business.profile import PROFILE
from src.business.schemes import UnknownSchemeError, get_scheme, list_scheme_views
from src.config.settings import Session, redis
from src.models.batch import BATCH_CONSUMED, BATCH_OPEN, BlindBatch
from src.models.run import Run
from src.schemas.resources import run_view
from src.services import batches, datasets
from src.services.audit import record
from src.utils.db_retry import run_with_retry

WAKE_KEY = "workbench:wake"
logger = logging.getLogger(__name__)


def require(db, run_id):
    run = db.get(Run, run_id)
    if run is None:
        raise HTTPException(404, "计算单不存在。")
    return run


def list_runs():
    with Session() as db:
        return [run_view(run) for run in db.scalars(select(Run).order_by(Run.created_at.desc(), Run.id.desc()))]


def list_schemes():
    return {"schemes": list_scheme_views(), "default": "mat32-aniso-19-11"}


def wake(run_id):
    try:
        with redis.pipeline() as commands:
            commands.lpush(WAKE_KEY, run_id)
            commands.ltrim(WAKE_KEY, 0, 99)
            commands.execute()
    except RedisError:
        logger.warning("Redis wake signal failed for %s. Worker will poll the database.", run_id)


def submit(body, actor):
    control = PROFILE["parameter"]
    if not control["min"] <= body.parameter <= control["max"]:
        raise HTTPException(422, f"「{control['label']}」超出允许范围。")
    requested_scheme = body.scheme or body.scheme_key
    requested_key = None
    if requested_scheme:
        try:
            requested_key = get_scheme(requested_scheme).key
        except UnknownSchemeError as exc:
            raise HTTPException(422, str(exc)) from exc

    def create_ticket():
        with Session.begin() as db:
            dataset = datasets.require(db, body.dataset_id)
            scheme_key = requested_key or batches.resolve_scheme_key(db, dataset, None)
            run = Run(
                dataset_id=dataset.id,
                scheme=scheme_key,
                batch_key=batches.key_of(dataset),
                label=body.label,
                parameter=body.parameter,
                actor=actor,
            )
            db.add(run)
            db.flush()
            # 批次盲测台账裁决：同批并发只接一份；读数前失败释放后可换方案。
            # 首次并发插入可能触发死锁，由 run_with_retry 重开事务后得到 409。
            batches.acquire_ticket(db, dataset=dataset, run_id=run.id, scheme_key=scheme_key)
            record(db, actor, "run_queued", run.id)
            return run_view(run), run.id

    response, run_id = run_with_retry(create_ticket)
    wake(run_id)
    return response


def resume(run_id, actor):
    """恢复中断的盲测评测：不接受任何方案/参数变更，只能续评原计算单。"""
    with Session.begin() as db:
        run = require(db, run_id)
        if run.status == "succeeded":
            raise HTTPException(409, "计算单已评测终结，无需恢复；结果可直接查询。")
        batch = db.scalar(select(BlindBatch).where(BlindBatch.active_run_id == run.id))
        # 只有「读数前失败并已释放名额」的旧票才必须另开新单；
        # 台账仍挂在本票（reserved/opened）时，中断恢复都只能续评原单原方案。
        released = batch is not None and batch.state == BATCH_OPEN and batch.active_run_id is None
        if run.status == "failed" and released:
            raise HTTPException(
                409,
                "该计算单在读取盲测读数之前已失败，批次盲测名额已释放；请用选定的新方案重新提交计算单。",
            )
        if batch is not None and batch.state == BATCH_CONSUMED:
            raise HTTPException(409, "该批次盲测已终结，不能恢复。")
        # 显式恢复：重新排队并清空旧租约/尝试计数；方案与参数保持原样。
        run.status = "queued"
        run.lease = None
        run.started_at = None
        run.finished_at = None
        run.error = None
        run.attempts = 0
        record(db, actor, "run_resumed", run.id)
        response = run_view(run)
    wake(run.id)
    return response
