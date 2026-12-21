from typing import Annotated

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
)

from app.models.enums import Role
from app.schemas.common import PrintableText, RequestModel, reject_null

Username = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=50, pattern=r"^[A-Za-z0-9._-]+$"
    ),
]
DisplayName = Annotated[PrintableText, StringConstraints(min_length=1, max_length=100)]
Password = Annotated[str, StringConstraints(min_length=10, max_length=128)]


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    display_name: str
    role: Role
    is_active: bool
    created_at: str
    last_login_at: str | None


class SetupStatus(BaseModel):
    needs_setup: bool


class AdminSetup(RequestModel):
    username: Username
    display_name: DisplayName
    password: Password = Field(repr=False)


class UserCreate(AdminSetup):
    role: Role


class UserUpdate(RequestModel):
    display_name: Annotated[DisplayName | None, BeforeValidator(reject_null)] = None
    role: Annotated[Role | None, BeforeValidator(reject_null)] = None
    is_active: Annotated[StrictBool | None, BeforeValidator(reject_null)] = None
    password: Annotated[Password | None, BeforeValidator(reject_null)] = Field(
        default=None, repr=False
    )


class LoginRequest(RequestModel):
    # Looser than the creation rules, so that a mistyped name is a failed login and not a
    # validation error.
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=128)] = Field(repr=False)
