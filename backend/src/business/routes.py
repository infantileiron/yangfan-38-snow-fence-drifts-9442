from collections import defaultdict

from fastapi import APIRouter, HTTPException

from src.config.settings import Session
from src.constants.workflow import Decision, Stage
from src.services import reviews, runs

from .dispatch import work_packets

router = APIRouter()


@router.get("/domain/snow-transect-packets/{run_id}", summary="读取样线补测次序与已签发走线")
def read_transect_packets(run_id: str):
    with Session() as db:
        run = runs.require(db, run_id)
        if run.status in (Stage.QUEUED.value, Stage.RUNNING.value):
            raise HTTPException(409, "计算仍在进行，完成后才能读取样线补测包。")
        if run.status != Stage.SUCCEEDED.value or run.result is None:
            raise HTTPException(409, "计算失败，没有可读取的样线补测包；可在计算单查看诊断。")
        # 只有盲测门槛通过（候选点预测已发布）才开放下游结构化数据；
        # 未过线的评测结果仍可通过 GET /api/runs/{id} 查询。
        if run.gate_passed is not True or run.result.get("gate_passed") is not True:
            raise HTTPException(
                409,
                "该计算单的盲测未过线，候选点预测未发布；请在计算单详情查看盲测指标与逐点结果。",
            )
        review = reviews.lookup(db, run_id)
        approved = review.samples if review and review.decision == Decision.APPROVE.value else []
        return {"run_id": run.id, "published": True, **work_packets(run.result["rows"], approved)}
