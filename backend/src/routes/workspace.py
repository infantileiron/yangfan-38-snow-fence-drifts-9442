from fastapi import APIRouter, Depends, HTTPException

from src.business.profile import PROFILE
from src.controllers import workspace
from src.routes.dependencies import analyst, current_account, reviewer
from src.schemas.requests import Import, ReviewRequest, RunRequest, SchemeSelectRequest
from src.services import audit, batches, datasets, exports, reviews, runs

router = APIRouter(dependencies=[Depends(current_account)])


@router.get("/profile")
def profile():
    return PROFILE


@router.get("/schemes")
def list_schemes():
    return runs.list_schemes()


@router.get("/datasets")
def list_datasets():
    return datasets.list_datasets()


@router.post("/datasets")
def import_dataset(body: Import, account=Depends(analyst)):
    return datasets.ingest(body.name, body.csv, account.email)


router.add_api_route("/datasets/{dataset_id}", workspace.dataset_details, methods=["GET"])
router.add_api_route("/datasets/{dataset_id}/csv", workspace.dataset_csv, methods=["GET"])


@router.get("/datasets/{dataset_id}/blind")
def dataset_blind_status(dataset_id: str):
    return batches.status_for_dataset(dataset_id)


@router.get("/datasets/{dataset_id}/blind-batch")
def dataset_blind_batch(dataset_id: str):
    return batches.status_for_dataset(dataset_id)


@router.post("/datasets/{dataset_id}/fit-comparison")
def dataset_fit_comparison(dataset_id: str):
    # 只读的拟合样线方案比较；任何登录角色都可查看，且不消耗盲测机会。
    return batches.comparison_for_dataset(dataset_id)


@router.post("/datasets/{dataset_id}/scheme-comparison")
def dataset_scheme_comparison(dataset_id: str):
    return batches.comparison_for_dataset(dataset_id)


@router.post("/datasets/{dataset_id}/schemes")
def select_dataset_scheme(dataset_id: str, body: SchemeSelectRequest, account=Depends(analyst)):
    key = body.chosen()
    if not key:
        raise HTTPException(422, "请指定要选定的拟合方案（scheme 或 scheme_key）。")
    try:
        return batches.select_scheme(dataset_id, key, account.email)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/datasets/{dataset_id}/scheme-select")
def select_dataset_scheme_alias(dataset_id: str, body: SchemeSelectRequest, account=Depends(analyst)):
    return select_dataset_scheme(dataset_id, body, account)


@router.get("/runs")
def list_runs():
    return runs.list_runs()


@router.post("/runs", status_code=202)
def queue_run(body: RunRequest, account=Depends(analyst)):
    return runs.submit(body, account.email)


@router.post("/runs/{run_id}/resume", status_code=202)
def resume_run(run_id: str, account=Depends(analyst)):
    return runs.resume(run_id, account.email)


@router.post("/runs/{run_id}/retry", status_code=202)
def retry_run(run_id: str, account=Depends(analyst)):
    return runs.resume(run_id, account.email)


router.add_api_route("/runs/{run_id}", workspace.run_details, methods=["GET"])
router.add_api_route("/runs/{run_id}/csv", exports.download, methods=["GET"])
router.add_api_route("/runs/{run_id}/handoff.csv", exports.signed_download, methods=["GET"])


@router.post("/runs/{run_id}/review", status_code=201)
def review_run(run_id: str, body: ReviewRequest, account=Depends(reviewer)):
    return reviews.sign(run_id, body, account.email)


router.add_api_route("/reviews", reviews.list_reviews, methods=["GET"])
router.add_api_route("/audit", audit.recent, methods=["GET"])
