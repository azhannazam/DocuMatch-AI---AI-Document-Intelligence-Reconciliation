from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AdminUser, Paging, RowId, Services, ViewerUser
from app.models.enums import EvalMetricGroup, EvalOutcome
from app.schemas.common import Page
from app.schemas.evaluation import DatasetOut, EvalItemOut, EvalRunOut, EvalRunStart

router = APIRouter(prefix="/evaluation", tags=["evaluation"])


@router.post("/runs", status_code=202)
def start_run(
    services: Services, current: AdminUser, request: EvalRunStart | None = None
) -> EvalRunOut:
    return services.evaluation.start_run(current.actor, request or EvalRunStart())


@router.get("/runs")
def list_runs(services: Services, _: ViewerUser, paging: Paging) -> Page[EvalRunOut]:
    return services.evaluation.list_runs(paging)


@router.get("/runs/{run_id}")
def get_run(services: Services, _: ViewerUser, run_id: RowId) -> EvalRunOut:
    return services.evaluation.get_run(run_id)


@router.get("/runs/{run_id}/items")
def list_items(
    services: Services,
    _: ViewerUser,
    run_id: RowId,
    paging: Paging,
    metric_group: Annotated[list[EvalMetricGroup] | None, Query()] = None,
    outcome: Annotated[list[EvalOutcome] | None, Query()] = None,
) -> Page[EvalItemOut]:
    """Each filter may be repeated; an item matches any of its values."""
    return services.evaluation.list_items(
        run_id,
        paging,
        [group.value for group in metric_group or ()],
        [value.value for value in outcome or ()],
    )


@router.get("/datasets")
def list_datasets(services: Services, _: ViewerUser) -> list[DatasetOut]:
    return services.evaluation.datasets()
