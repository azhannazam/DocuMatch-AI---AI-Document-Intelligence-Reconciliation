from typing import Annotated, Any, Literal

from pydantic import BaseModel, StringConstraints

from app.evaluation.ground_truth import VERSION_PATTERN
from app.models.enums import EvalMetricGroup, EvalOutcome, EvalRunStatus
from app.schemas.common import RequestModel

DatasetVersion = Annotated[str, StringConstraints(pattern=VERSION_PATTERN)]


class MetricOut(BaseModel):
    """``value`` is None when there was nothing to count: not measured, never 0 % or 100 %."""

    value: float | None
    numerator: int
    denominator: int


class DuplicateMetricOut(MetricOut):
    """``value`` is the precision, over TP + FP."""

    precision: float | None
    recall: float | None
    tp: int
    fp: int
    fn: int


class MatchingMetricOut(MetricOut):
    """``value`` is the accuracy per invoice; precision and recall are over (invoice, payment)
    pairs.
    """

    precision: float | None
    recall: float | None
    auto_precision: float | None
    auto_pairs: int
    wrong_auto_pairs: int
    # Wrong invoices whose payment went to the other copy of a true duplicate pair.
    duplicate_mixups: int = 0
    # Right invoices whose payment also pays an invoice that got no prediction.
    partial_multi: int = 0


class HumanReviewMetricOut(MetricOut):
    by_status: dict[str, int]


class EvalMetricsOut(BaseModel):
    invoice_number: MetricOut
    total_amount: MetricOut
    invoice_date: MetricOut
    supplier_name: MetricOut
    duplicates: DuplicateMetricOut
    matching: MatchingMetricOut
    human_review: HumanReviewMetricOut
    review_usefulness: MetricOut


class EvalRunOut(BaseModel):
    id: int
    status: EvalRunStatus
    dataset_name: str
    dataset_version: str
    model_name: str
    prompt_version: str
    ocr_engine: str
    git_commit: str | None
    n_documents: int
    started_at: str
    finished_at: str | None
    # From 0 to 1 while the run is going.
    progress: float | None
    metrics: EvalMetricsOut | None
    environment: dict[str, Any] | None
    error_message: str | None
    source: Literal["APP", "CLI"]


class EvalItemOut(BaseModel):
    id: int
    metric_group: EvalMetricGroup
    item_key: str
    expected: str | None
    actual: str | None
    outcome: EvalOutcome


class EvalRunStart(RequestModel):
    """Without a version, the newest dataset that can be used."""

    dataset_version: DatasetVersion | None = None


class DatasetOut(BaseModel):
    version: str
    documents: int
    available: bool
