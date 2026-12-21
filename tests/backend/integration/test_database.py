import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app import db as db_module
from app.db import Database
from app.models import AuditEntry, Base, Setting
from app.services import audit
from app.services.audit import SYSTEM, Action, EntityType
from support import audit_entries, chain_status


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    database = Database(tmp_path / "app.db")
    database.migrate()
    yield database
    database.dispose()


def add_entry(session: Session, number: int) -> None:
    audit.record(session, SYSTEM, Action.BATCH_CREATED, EntityType.BATCH, number, after={"n": 1.5})


def raw(db: Database) -> sqlite3.Connection:
    return sqlite3.connect(str(db._engine.url.database))


# --- Schema ---


def describe(path: Path) -> dict[str, Any]:
    """Everything about the tables that SQLite can report, independent of how it was written."""
    connection = sqlite3.connect(path)
    tables = connection.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name <> 'alembic_version'"
    ).fetchall()
    result = {}
    for name, sql in tables:
        columns = {
            # A primary key is never null, but only one of the two definitions says so.
            (column, kind.upper(), notnull or pk, str(default).strip("'"), pk)
            for _, column, kind, notnull, default, pk, _ in connection.execute(
                f"PRAGMA table_xinfo({name})"
            )
        }
        indexes = {
            (
                None if origin != "c" else index,
                unique,
                tuple(
                    (column, collation)
                    for _, _, column, _, collation, is_key in connection.execute(
                        f"PRAGMA index_xinfo('{index}')"
                    )
                    if is_key
                ),
            )
            for _, index, unique, origin, _ in connection.execute(f"PRAGMA index_list({name})")
        }
        foreign_keys = {
            tuple(row[2:]) for row in connection.execute(f"PRAGMA foreign_key_list({name})")
        }
        result[name] = (columns, indexes, foreign_keys, checks(sql))
    connection.close()
    return result


def checks(sql: str) -> list[str]:
    found = []
    for match in re.finditer(r"CHECK\s*\(", sql):
        depth, end = 1, match.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(sql[end], 0)
            end += 1
        found.append(re.sub(r"\s+", "", sql[match.end() : end - 1]))
    return sorted(found)


def test_models_and_migration_do_not_drift(db: Database, tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'models.db'}")
    Base.metadata.create_all(engine)
    engine.dispose()
    # Alembic's own comparison ignores CHECK constraints and collations, and misreads inline
    # foreign keys on SQLite.
    assert describe(tmp_path / "app.db") == describe(tmp_path / "models.db")


def test_schema_matches_the_specification(tmp_path: Path, db: Database) -> None:
    specification = Path(__file__).parents[3] / "Project_1_Technical_Specification.md"
    if not specification.exists():
        pytest.skip("the specification is not part of this checkout")
    content = specification.read_text(encoding="utf-8")
    connection = sqlite3.connect(tmp_path / "spec.db")
    for name in ("users", "batches", "documents", "audit_log", "jobs", "settings"):
        ddl = re.search(rf"CREATE TABLE {name} \(.*?\n\);", content, re.DOTALL)
        assert ddl is not None
        connection.execute(ddl[0])
        for index in re.findall(rf"CREATE INDEX \w+\s+ON {name}\(.*?\);", content):
            connection.execute(index)
    connection.close()
    expected = {
        name: (columns, indexes, keys, [re.sub(r"--.*", "", check) for check in checks_])
        for name, (columns, indexes, keys, checks_) in describe(tmp_path / "spec.db").items()
    }
    assert describe(tmp_path / "app.db") == expected


def test_default_settings_are_seeded(db: Database) -> None:
    with db.read() as session:
        values = {row.key: row.value_json for row in session.scalars(select(Setting))}
    assert len(values) == 11
    assert values["review_confidence_threshold"] == "0.80"
    assert values["require_approval_for_auto_matches"] == "false"


def test_migrating_twice_is_harmless(db: Database) -> None:
    db.migrate()


def test_failed_migration_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from alembic import op

    database = Database(tmp_path / "broken.db")

    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("seeding failed")

    monkeypatch.setattr(op, "bulk_insert", fail)
    with pytest.raises(RuntimeError, match="seeding failed"):
        database.migrate()
    connection = sqlite3.connect(tmp_path / "broken.db")
    assert connection.execute("SELECT count(*) FROM sqlite_master").fetchone() == (0,)
    connection.close()
    database.dispose()


# --- Transactions ---


def test_pragmas_apply_to_every_connection(db: Database) -> None:
    with db.read() as first, db.read() as second, db.write() as third:
        for session in (first, second, third):
            values = [
                session.scalar(text(f"PRAGMA {name}"))
                for name in ("journal_mode", "foreign_keys", "busy_timeout", "synchronous")
            ]
            assert values == ["wal", 1, 5000, 1]


def test_write_takes_the_lock_at_once_and_reads_do_not(db: Database) -> None:
    other = raw(db)
    other.execute("PRAGMA busy_timeout = 0")
    with db.read() as session:
        session.scalar(select(Setting.key).limit(1))
        other.execute("BEGIN IMMEDIATE")
        other.execute("ROLLBACK")
    with db.write():
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("BEGIN IMMEDIATE")
        with db.read() as session:
            assert session.scalar(select(Setting.key).limit(1))
    other.close()


def test_read_keeps_one_snapshot(db: Database) -> None:
    with db.read() as reader:
        assert reader.scalars(select(AuditEntry)).all() == []
        with db.write() as writer:
            add_entry(writer, 1)
        reader.expire_all()
        assert reader.scalars(select(AuditEntry)).all() == []


def test_failed_write_rolls_back(db: Database) -> None:
    with pytest.raises(ValueError, match="stop"), db.write() as session:
        add_entry(session, 1)
        raise ValueError("stop")
    assert audit_entries(db) == []


def test_busy_database_is_retried_then_reported(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = db_module._on_connect

    def impatient(connection: sqlite3.Connection, record: object) -> None:
        connect(connection, record)
        connection.execute("PRAGMA busy_timeout = 0")

    monkeypatch.setattr(db_module, "_on_connect", impatient)
    database = Database(Path(str(db._engine.url.database)))
    blocker = sqlite3.connect(str(db._engine.url.database), check_same_thread=False)
    blocker.execute("BEGIN IMMEDIATE")
    with pytest.raises(OperationalError, match="locked"), database.write():
        pass

    release = threading.Timer(0.2, blocker.rollback)
    release.start()
    started = time.monotonic()
    with database.write() as session:
        add_entry(session, 1)
    assert time.monotonic() - started < 2
    release.join()
    blocker.close()
    database.dispose()
    assert len(audit_entries(db)) == 1


def test_foreign_keys_are_enforced(db: Database) -> None:
    with pytest.raises(IntegrityError), db.write() as session:
        session.execute(
            text(
                "INSERT INTO batches (name, currency, created_by, created_at) "
                "VALUES ('x', 'MYR', 42, 'now')"
            )
        )


# --- Audit chain ---


def test_audit_log_is_append_only(db: Database) -> None:
    with db.write() as session:
        add_entry(session, 1)
    for statement in ("UPDATE audit_log SET action = 'X'", "DELETE FROM audit_log"):
        with pytest.raises(IntegrityError, match="append-only"), db.write() as session:
            session.execute(text(statement))
    assert len(audit_entries(db)) == 1


def test_chain_links_entries(db: Database) -> None:
    assert chain_status(db).valid
    for number in range(3):
        with db.write() as session:
            add_entry(session, number)
    entries = audit_entries(db)
    assert entries[0].prev_hash == "0" * 64
    assert [entry.prev_hash for entry in entries[1:]] == [e.entry_hash for e in entries[:-1]]
    status = chain_status(db)
    assert (status.valid, status.entries, status.first_invalid_id) == (True, 3, None)


@pytest.mark.parametrize(
    "tampering",
    [
        "UPDATE audit_log SET after_json = '{\"n\":2.5}' WHERE id = 2",
        "UPDATE audit_log SET after_json = 'not json' WHERE id = 2",
        "UPDATE audit_log SET actor_type = 'AI' WHERE id = 2",
        "UPDATE audit_log SET occurred_at = '2020-01-01T00:00:00.000Z' WHERE id = 2",
        "UPDATE audit_log SET entry_hash = 'x' WHERE id = 2",
        "UPDATE audit_log SET batch_id = 9 WHERE id = 2",
    ],
)
def test_chain_detects_changes(db: Database, tampering: str) -> None:
    for number in range(3):
        with db.write() as session:
            add_entry(session, number)
    connection = raw(db)
    connection.execute("DROP TRIGGER audit_log_no_update")
    connection.execute(tampering)
    connection.commit()
    connection.close()
    status = chain_status(db)
    assert not status.valid
    assert status.first_invalid_id == 2


def test_chain_detects_a_missing_entry(db: Database) -> None:
    for number in range(3):
        with db.write() as session:
            add_entry(session, number)
    connection = raw(db)
    connection.execute("DROP TRIGGER audit_log_no_delete")
    connection.execute("DELETE FROM audit_log WHERE id = 2")
    connection.commit()
    connection.close()
    assert chain_status(db).first_invalid_id == 3
