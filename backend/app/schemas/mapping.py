from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from app.pipelines.types import AmountStyle
from app.schemas.common import PrintableText, RequestModel

ProfileName = Annotated[PrintableText, StringConstraints(min_length=1, max_length=100)]
Version = Annotated[int, Field(ge=1)]


class PreviewRow(BaseModel):
    row: int
    cells: list[str]


class MappingOut(BaseModel):
    sheets: list[str]
    sheet: str
    header_row: int
    headers: list[str]
    preview: list[PreviewRow]
    # Target (txn_date, description, ...) to header.
    columns: dict[str, str]
    date_format: str | None
    amount_style: AmountStyle | None
    negative_is_debit: bool
    unclear: list[str]
    profile_name: str | None


class MappingConfirm(RequestModel):
    version: Version
    sheet: Annotated[str, StringConstraints(max_length=200)]
    columns: dict[str, Annotated[str, StringConstraints(max_length=1000)]]
    date_format: str
    amount_style: AmountStyle
    negative_is_debit: bool = True
    save_as_profile: ProfileName | None = None
