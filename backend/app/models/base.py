from collections.abc import Iterable

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def one_of(column: str, values: Iterable[str]) -> str:
    """SQL for a CHECK constraint limiting ``column`` to ``values``."""
    return f"{column} IN ({', '.join(repr(str(value)) for value in values)})"
