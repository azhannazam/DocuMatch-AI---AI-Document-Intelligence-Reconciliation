"""Matching and validation: matching runs, match groups and their items, exceptions.

The DDL is written out so that it can be compared with section 6.3 of the specification. The added
columns and the setting ``suspicious_rules`` are described in docs/phase-3-contract.md, section 5.

Revision ID: 0003
Revises: 0002
"""

import json

import sqlalchemy as sa

from alembic import op
from app.timeutil import utc_now

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    ("batches", "data_version", "INTEGER NOT NULL DEFAULT 0"),
    ("bank_transactions", "ai_hints_json", "TEXT"),
)

SCHEMA = (
    """
    CREATE TABLE matching_runs (
      id           INTEGER PRIMARY KEY,
      batch_id     INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      config_json  TEXT    NOT NULL,
      status       TEXT    NOT NULL CHECK (status IN ('RUNNING','SUCCEEDED','FAILED')),
      stats_json   TEXT,
      started_by   INTEGER REFERENCES users(id),
      started_at   TEXT    NOT NULL,
      finished_at  TEXT,
      data_version INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE match_groups (
      id               INTEGER PRIMARY KEY,
      batch_id         INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      matching_run_id  INTEGER REFERENCES matching_runs(id) ON DELETE SET NULL,
      match_type       TEXT    NOT NULL
                       CHECK (match_type IN ('ONE_TO_ONE','ONE_TO_MANY','MANY_TO_ONE')),
      origin           TEXT    NOT NULL CHECK (origin IN ('ENGINE','MANUAL')),
      status           TEXT    NOT NULL
                       CHECK (status IN ('SUGGESTED','AUTO_MATCHED','APPROVED','REJECTED')),
      score            REAL    CHECK (score BETWEEN 0 AND 100),
      score_breakdown_json TEXT,
      rule_checks_json TEXT    NOT NULL,
      all_gates_passed INTEGER NOT NULL CHECK (all_gates_passed IN (0,1)),
      ai_rationale     TEXT,
      pair_key         TEXT    NOT NULL,
      decided_by       INTEGER REFERENCES users(id),
      decided_at       TEXT,
      decision_note    TEXT,
      created_at       TEXT    NOT NULL,
      CHECK (status <> 'AUTO_MATCHED' OR all_gates_passed = 1),
      CHECK (status NOT IN ('APPROVED','REJECTED') OR decided_by IS NOT NULL)
    )
    """,
    "CREATE INDEX ix_mg_batch_status ON match_groups(batch_id, status)",
    "CREATE INDEX ix_mg_pair_key     ON match_groups(batch_id, pair_key)",
    """
    CREATE TABLE match_group_items (
      id                  INTEGER PRIMARY KEY,
      match_group_id      INTEGER NOT NULL REFERENCES match_groups(id) ON DELETE CASCADE,
      invoice_id          INTEGER REFERENCES invoices(id) ON DELETE CASCADE,
      receipt_id          INTEGER REFERENCES receipts(id) ON DELETE CASCADE,
      bank_transaction_id INTEGER REFERENCES bank_transactions(id) ON DELETE CASCADE,
      allocated_minor     INTEGER NOT NULL CHECK (allocated_minor >= 0),
      CHECK ( (invoice_id IS NOT NULL) + (receipt_id IS NOT NULL)
              + (bank_transaction_id IS NOT NULL) = 1 )
    )
    """,
    "CREATE INDEX ix_mgi_group   ON match_group_items(match_group_id)",
    "CREATE INDEX ix_mgi_invoice ON match_group_items(invoice_id)",
    "CREATE INDEX ix_mgi_receipt ON match_group_items(receipt_id)",
    "CREATE INDEX ix_mgi_bt      ON match_group_items(bank_transaction_id)",
    """
    CREATE TABLE exceptions (
      id               INTEGER PRIMARY KEY,
      batch_id         INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      exception_type   TEXT NOT NULL CHECK (exception_type IN (
                         'DUPLICATE_INVOICE','DUPLICATE_PAYMENT','AMOUNT_MISMATCH',
                         'ARITHMETIC_MISMATCH',
                         'MISSING_PAYMENT','MISSING_INVOICE','MISSING_RECEIPT',
                         'SUSPICIOUS_TRANSACTION','LOW_CONFIDENCE_EXTRACTION','EXTRACTION_FAILED',
                         'DATE_ANOMALY','CURRENCY_MISMATCH')),
      rule_code        TEXT NOT NULL,
      severity         TEXT NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH')),
      entity_type      TEXT NOT NULL CHECK (entity_type IN
                         ('DOCUMENT','INVOICE','RECEIPT','BANK_TRANSACTION','MATCH_GROUP')),
      entity_id        INTEGER NOT NULL,
      related_entity_type TEXT,
      related_entity_id   INTEGER,
      details_json     TEXT NOT NULL,
      status           TEXT NOT NULL DEFAULT 'OPEN'
                       CHECK (status IN ('OPEN','APPROVED','REJECTED','RESOLVED')),
      resolution_note  TEXT,
      resolved_by      INTEGER REFERENCES users(id),
      resolved_at      TEXT,
      dedupe_key       TEXT NOT NULL,
      created_at       TEXT NOT NULL,
      UNIQUE (batch_id, dedupe_key),
      CHECK (status = 'OPEN' OR (resolved_by IS NOT NULL AND resolution_note IS NOT NULL)
             OR status = 'RESOLVED')
    )
    """,
    "CREATE INDEX ix_exc_batch_status ON exceptions(batch_id, status, severity)",
    "CREATE INDEX ix_exc_entity       ON exceptions(entity_type, entity_id)",
)

ALL_SUSPICIOUS_RULES = ["SUS-1", "SUS-2", "SUS-3", "SUS-4", "SUS-5", "SUS-6", "SUS-7"]
_SETTINGS = sa.table("settings", sa.column("key"), sa.column("value_json"), sa.column("updated_at"))


def upgrade() -> None:
    # In place, as in 0002: rebuilding a table would trigger ON DELETE CASCADE on its children.
    for table, column, definition in NEW_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for statement in SCHEMA:
        op.execute(statement)
    op.bulk_insert(
        _SETTINGS,
        [
            {
                "key": "suspicious_rules",
                "value_json": json.dumps(ALL_SUSPICIOUS_RULES),
                "updated_at": utc_now(),
            }
        ],
    )


def downgrade() -> None:
    op.execute("DELETE FROM settings WHERE key = 'suspicious_rules'")
    for table in ("exceptions", "match_group_items", "match_groups", "matching_runs"):
        op.execute(f"DROP TABLE {table}")
    for table, column, _ in reversed(NEW_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
