from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Role, User
from app.repositories.paging import PageRequest, fetch_page


def get(session: Session, user_id: int) -> User | None:
    return session.get(User, user_id)


def get_by_username(session: Session, username: str) -> User | None:
    # The column's NOCASE collation makes this comparison ignore case.
    return session.scalar(select(User).where(User.username == username))


def any_exist(session: Session) -> bool:
    return session.scalar(select(User.id).limit(1)) is not None


def other_active_admin_exists(session: Session, user_id: int) -> bool:
    query = select(func.count()).where(
        User.role == Role.ADMIN, User.is_active == 1, User.id != user_id
    )
    return bool(session.scalar(query))


def list_page(session: Session, paging: PageRequest) -> tuple[list[User], int]:
    return fetch_page(session, select(User).order_by(User.id), paging)
