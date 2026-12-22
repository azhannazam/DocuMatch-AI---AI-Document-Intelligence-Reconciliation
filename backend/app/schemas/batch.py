import re
from datetime import date
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, StringConstraints

from app.models.enums import BatchStatus, DocStatus, DocType
from app.pipelines.types import DateOrder
from app.schemas.common import PrintableText, RequestModel, UserRef, reject_null

BatchName = Annotated[PrintableText, StringConstraints(min_length=1, max_length=120)]
Currency = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{3}$")
]


def _calendar_date(value: Any) -> Any:
    # Pydantic would also accept timestamps and numbers.
    if value is None or (isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
        return value
    raise ValueError("must be a date in the form YYYY-MM-DD")


CalendarDate = Annotated[date | None, BeforeValidator(_calendar_date)]


class BatchCreate(RequestModel):
    name: BatchName
    currency: Currency
    period_start: CalendarDate = None
    period_end: CalendarDate = None
    date_order: DateOrder | None = None


class BatchUpdate(RequestModel):
    name: Annotated[BatchName | None, BeforeValidator(reject_null)] = None
    period_start: CalendarDate = None
    period_end: CalendarDate = None
    date_order: DateOrder | None = None


class BatchOut(BaseModel):
    id: int
    name: str
    currency: str
    period_start: str | None
    period_end: str | None
    status: BatchStatus
    created_by: UserRef
    created_at: str
    closed_at: str | None
    date_order: DateOrder | None
    document_count: int
    open_exceptions: int


class DocumentCounts(BaseModel):
    total: int
    by_type: dict[DocType, int]
    by_status: dict[DocStatus, int]


class BatchDetail(BatchOut):
    documents: DocumentCounts


class BatchClose(RequestModel):
    acknowledge_open_exceptions: bool = False
