"""SQLite access: engine, PRAGMAs, transactions and migrations."""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import URL, Connection, Engine, create_engine, event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from alembic import command

_ALEMBIC_DIR = Path(__file__).resolve().parents[1] / "alembic"
_BUSY_RETRY_DELAYS = (0.1, 0.3, 0.9)
_SQLITE_PRIMARY_CODE = 0xFF


def _on_connect(dbapi_connection: sqlite3.Connection, _: Any) -> None:
    # Stop the driver from opening transactions itself. In its legacy mode it begins a deferred
    # one before the first write only, so reads would not see a stable snapshot and
    # BEGIN IMMEDIATE could not be used. _on_begin issues BEGIN explicitly instead.
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA busy_timeout = 5000")
    cursor.execute("PRAGMA journal_mode = WAL")
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.execute("PRAGMA synchronous = NORMAL")
    cursor.close()


def _on_begin(connection: Connection) -> None:
    immediate = connection.get_execution_options().get("begin_immediate", False)
    connection.exec_driver_sql("BEGIN IMMEDIATE" if immediate else "BEGIN")


def _is_busy(error: OperationalError) -> bool:
    code = getattr(error.orig, "sqlite_errorcode", 0)
    return code & _SQLITE_PRIMARY_CODE == sqlite3.SQLITE_BUSY


class Database:
    """Hands out sessions. ``write`` holds SQLite's write lock from its first statement, so
    whatever is read inside it cannot change before the commit. ``read`` never takes that lock.
    """

    def __init__(self, path: Path) -> None:
        self._engine: Engine = create_engine(
            URL.create("sqlite", database=str(path)),
            connect_args={"check_same_thread": False},
            pool_size=10,
            max_overflow=40,
            # Statement parameters may contain password hashes; keep them out of the logs.
            hide_parameters=True,
        )
        event.listen(self._engine, "connect", _on_connect)
        event.listen(self._engine, "begin", _on_begin)
        self._write_engine = self._engine.execution_options(begin_immediate=True)

    @contextmanager
    def read(self) -> Iterator[Session]:
        with Session(self._engine) as session:
            yield session

    @contextmanager
    def write(self) -> Iterator[Session]:
        session = self._begin_write()
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def _begin_write(self) -> Session:
        for delay in (*_BUSY_RETRY_DELAYS, None):
            session = Session(self._write_engine)
            try:
                session.connection()
            except OperationalError as error:
                session.close()
                if delay is None or not _is_busy(error):
                    raise
                time.sleep(delay)
            else:
                return session
        raise AssertionError("unreachable")  # pragma: no cover

    def migrate(self) -> None:
        """Bring the schema to the latest version. A failed migration is rolled back."""
        config = Config()
        config.set_main_option("script_location", str(_ALEMBIC_DIR).replace("%", "%%"))
        with self.connect_for_migration() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")

    def connect_for_migration(self) -> Connection:
        return self._write_engine.connect()

    def dispose(self) -> None:
        self._engine.dispose()
