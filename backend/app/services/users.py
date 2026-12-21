"""Accounts, first-run setup and login."""

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.db import Database
from app.errors import ApiError, ErrorCode, not_found
from app.models import Role, User
from app.repositories import users as repository
from app.repositories.paging import PageRequest
from app.schemas.common import Page
from app.schemas.user import AdminSetup, LoginRequest, UserCreate, UserOut, UserUpdate
from app.security import LoginLimiter, Passwords, Sessions
from app.services import audit
from app.services.audit import SYSTEM, Action, Actor, EntityType
from app.timeutil import utc_now

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CurrentUser:
    user: UserOut
    # Set when the browser should receive a fresh cookie.
    renewed_token: str | None

    @property
    def actor(self) -> Actor:
        return Actor.user(self.user.id)


@dataclass(frozen=True, slots=True)
class UserWithToken:
    user: UserOut
    token: str


def _snapshot(user: User) -> dict[str, Any]:
    """What the audit log keeps. Never add the password hash."""
    return {
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": bool(user.is_active),
    }


class UserService:
    def __init__(
        self, db: Database, passwords: Passwords, sessions: Sessions, limiter: LoginLimiter
    ) -> None:
        self._db = db
        self._passwords = passwords
        self._sessions = sessions
        self._limiter = limiter

    # --- Setup and login ---

    def needs_setup(self) -> bool:
        with self._db.read() as session:
            return not repository.any_exist(session)

    def set_up_admin(self, request: AdminSetup) -> UserWithToken:
        """Create the first account and log it in."""
        return self._create_first_admin(request, from_command_line=False)

    def create_admin_from_command_line(self, request: AdminSetup) -> UserOut:
        """Create the first account without a login."""
        return self._create_first_admin(request, from_command_line=True).user

    def _create_first_admin(self, request: AdminSetup, *, from_command_line: bool) -> UserWithToken:
        # Checked before the slow hash, and again below under the write lock, which is what
        # makes concurrent requests safe.
        if not self.needs_setup():
            raise _already_set_up()
        password_hash = self._passwords.hash(request.password)
        with self._db.write() as session:
            if repository.any_exist(session):
                raise _already_set_up()
            user = _add_user(session, request, Role.ADMIN, password_hash)
            audit.record(
                session,
                SYSTEM if from_command_line else Actor.user(user.id),
                Action.USER_CREATED,
                EntityType.USER,
                user.id,
                after=_snapshot(user),
                metadata={"first_run_setup": True},
            )
            if not from_command_line:
                _record_login(session, user)
            return self._with_token(user)

    def log_in(self, request: LoginRequest) -> UserWithToken:
        retry_after = self._limiter.begin_attempt(request.username)
        if retry_after:
            logger.warning("login_locked_out")
            raise ApiError(
                ErrorCode.RATE_LIMITED,
                "Too many failed logins. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )
        with self._db.read() as session:
            user = repository.get_by_username(session, request.username)
            password_hash = user.password_hash if user else None
        if not self._passwords.verify(password_hash, request.password):
            raise _invalid_credentials()
        with self._db.write() as session:
            # Read again: the account may have changed while the hash was computed.
            user = repository.get_by_username(session, request.username)
            if user is None or not user.is_active or user.password_hash != password_hash:
                raise _invalid_credentials()
            _record_login(session, user)
            result = self._with_token(user)
        self._limiter.succeeded(request.username)
        return result

    def authenticate(self, cookie: str | None) -> CurrentUser:
        """The user a session cookie belongs to. The account is read on every request, so
        deactivation, role and password changes take effect immediately.
        """
        token = self._sessions.read(cookie) if cookie else None
        if token is not None:
            with self._db.read() as session:
                user = repository.get(session, token.user_id)
                if user and user.is_active and self._sessions.matches(token, user.password_hash):
                    renewed = (
                        self._sessions.issue(user.id, user.password_hash)
                        if self._sessions.needs_renewal(token)
                        else None
                    )
                    return CurrentUser(UserOut.model_validate(user), renewed)
        raise ApiError(ErrorCode.NOT_AUTHENTICATED, "Please log in.")

    def is_logged_in(self, cookie: str | None) -> bool:
        try:
            self.authenticate(cookie)
        except ApiError:
            return False
        return True

    def _with_token(self, user: User) -> UserWithToken:
        return UserWithToken(
            UserOut.model_validate(user), self._sessions.issue(user.id, user.password_hash)
        )

    # --- Management ---

    def list_users(self, paging: PageRequest) -> Page[UserOut]:
        with self._db.read() as session:
            users, total = repository.list_page(session, paging)
            return Page[UserOut](
                items=[UserOut.model_validate(user) for user in users],
                page=paging.page,
                page_size=paging.page_size,
                total=total,
            )

    def create_user(self, actor: Actor, request: UserCreate) -> UserOut:
        password_hash = self._passwords.hash(request.password)
        with self._db.write() as session:
            if repository.get_by_username(session, request.username):
                raise ApiError(ErrorCode.USERNAME_TAKEN, "This username is already in use.")
            user = _add_user(session, request, request.role, password_hash)
            audit.record(
                session,
                actor,
                Action.USER_CREATED,
                EntityType.USER,
                user.id,
                after=_snapshot(user),
            )
            return UserOut.model_validate(user)

    def update_user(self, actor: Actor, user_id: int, request: UserUpdate) -> UserWithToken:
        """Apply the change. The token is for callers who edited their own account: a password
        change would otherwise end the session they are using.
        """
        password_hash = self._passwords.hash(request.password) if request.password else None
        with self._db.write() as session:
            user = repository.get(session, user_id)
            if user is None:
                raise not_found("User")
            before = _snapshot(user)
            if request.display_name is not None:
                user.display_name = request.display_name
            if request.role is not None:
                user.role = request.role.value
            if request.is_active is not None:
                user.is_active = int(request.is_active)
            if password_hash is not None:
                user.password_hash = password_hash
            is_active_admin = user.role == Role.ADMIN and user.is_active
            if not is_active_admin and not repository.other_active_admin_exists(session, user_id):
                raise ApiError(
                    ErrorCode.INVALID_STATE_TRANSITION, "At least one active admin must remain."
                )
            after = _snapshot(user)
            if after != before or password_hash is not None:
                audit.record(
                    session,
                    actor,
                    Action.USER_UPDATED,
                    EntityType.USER,
                    user_id,
                    before=before,
                    after=after,
                    metadata={"password_changed": password_hash is not None},
                )
            result = self._with_token(user)
        if password_hash is not None:
            # A reset is how an admin helps someone who is locked out.
            self._limiter.succeeded(result.user.username)
        return result


def _add_user(session: Session, request: AdminSetup, role: Role, password_hash: str) -> User:
    user = User(
        username=request.username,
        display_name=request.display_name,
        password_hash=password_hash,
        role=role.value,
        is_active=1,
        created_at=utc_now(),
    )
    session.add(user)
    session.flush()
    return user


def _record_login(session: Session, user: User) -> None:
    user.last_login_at = utc_now()
    audit.record(session, Actor.user(user.id), Action.USER_LOGIN, EntityType.USER, user.id)


def _already_set_up() -> ApiError:
    return ApiError(ErrorCode.SETUP_ALREADY_COMPLETE, "Setup has already been completed.")


def _invalid_credentials() -> ApiError:
    logger.info("login_failed")
    return ApiError(ErrorCode.INVALID_CREDENTIALS, "Wrong username or password.")
