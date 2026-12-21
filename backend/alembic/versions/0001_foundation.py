"""Foundation: users, batches, documents, jobs, audit log and settings.

The DDL is written out so that it can be compared with section 6.3 of the specification.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa

from alembic import op
from app.timeutil import utc_now

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = (
    """
    CREATE TABLE users (
      id             INTEGER PRIMARY KEY,
      username       TEXT    NOT NULL UNIQUE COLLATE NOCASE,
      display_name   TEXT    NOT NULL,
      password_hash  TEXT    NOT NULL,
      role           TEXT    NOT NULL CHECK (role IN ('admin','reviewer','viewer')),
      is_active      INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
      created_at     TEXT    NOT NULL,
      last_login_at  TEXT
    )
    """,
    """
    CREATE TABLE batches (
      id            INTEGER PRIMARY KEY,
      name          TEXT    NOT NULL,
      currency      TEXT    NOT NULL CHECK (length(currency) = 3),
      period_start  TEXT,
      period_end    TEXT,
      status        TEXT    NOT NULL DEFAULT 'OPEN'
                    CHECK (status IN ('OPEN','PROCESSING','READY_FOR_REVIEW','CLOSED')),
      created_by    INTEGER NOT NULL REFERENCES users(id),
      created_at    TEXT    NOT NULL,
      closed_at     TEXT,
      CHECK (period_start IS NULL OR period_end IS NULL OR period_start <= period_end)
    )
    """,
    """
    CREATE INDEX ix_batches_status ON batches(status)
    """,
    """
    CREATE TABLE documents (
      id                 INTEGER PRIMARY KEY,
      batch_id           INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      doc_type           TEXT    NOT NULL DEFAULT 'UNKNOWN'
                         CHECK (doc_type IN ('INVOICE','RECEIPT','BANK_STATEMENT','TRANSACTION_LISTING','UNKNOWN')),
      doc_type_source    TEXT    NOT NULL DEFAULT 'AUTO' CHECK (doc_type_source IN ('AUTO','USER')),
      original_filename  TEXT    NOT NULL,
      stored_path        TEXT    NOT NULL,
      mime_type          TEXT    NOT NULL,
      file_size_bytes    INTEGER NOT NULL CHECK (file_size_bytes > 0),
      sha256             TEXT    NOT NULL CHECK (length(sha256) = 64),
      page_count         INTEGER,
      status             TEXT    NOT NULL DEFAULT 'UPLOADED'
                         CHECK (status IN ('UPLOADED','QUEUED','OCR_RUNNING','EXTRACTING',
                                           'MAPPING_REQUIRED','EXTRACTED','NEEDS_REVIEW','VERIFIED','FAILED')),
      overall_confidence REAL    CHECK (overall_confidence BETWEEN 0 AND 1),
      error_code         TEXT,
      error_message      TEXT,
      timings_json       TEXT,
      uploaded_by        INTEGER NOT NULL REFERENCES users(id),
      uploaded_at        TEXT    NOT NULL,
      verified_by        INTEGER REFERENCES users(id),
      verified_at        TEXT,
      UNIQUE (batch_id, sha256)
    )
    """,
    """
    CREATE INDEX ix_documents_batch_status ON documents(batch_id, status)
    """,
    """
    CREATE INDEX ix_documents_batch_type   ON documents(batch_id, doc_type)
    """,
    """
    CREATE TABLE jobs (
      id           INTEGER PRIMARY KEY,
      job_type     TEXT NOT NULL CHECK (job_type IN
                     ('PROCESS_DOCUMENT','RUN_MATCHING','RUN_VALIDATION','GENERATE_EXPORT','RUN_EVALUATION')),
      payload_json TEXT NOT NULL,
      batch_id     INTEGER,
      status       TEXT NOT NULL DEFAULT 'QUEUED'
                   CHECK (status IN ('QUEUED','RUNNING','SUCCEEDED','FAILED','CANCELLED')),
      attempts     INTEGER NOT NULL DEFAULT 0,
      max_attempts INTEGER NOT NULL DEFAULT 3,
      run_after    TEXT NOT NULL,
      locked_at    TEXT,
      progress     REAL NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
      last_error   TEXT,
      created_at   TEXT NOT NULL,
      finished_at  TEXT
    )
    """,
    """
    CREATE INDEX ix_jobs_pick ON jobs(status, run_after)
    """,
    """
    CREATE TABLE audit_log (
      id            INTEGER PRIMARY KEY,
      occurred_at   TEXT NOT NULL,
      actor_type    TEXT NOT NULL CHECK (actor_type IN ('USER','SYSTEM','AI')),
      actor_user_id INTEGER REFERENCES users(id),
      action        TEXT NOT NULL,
      entity_type   TEXT NOT NULL,
      entity_id     INTEGER,
      batch_id      INTEGER,
      before_json   TEXT,
      after_json    TEXT,
      metadata_json TEXT,
      prev_hash     TEXT NOT NULL,
      entry_hash    TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE INDEX ix_audit_batch_time ON audit_log(batch_id, occurred_at)
    """,
    """
    CREATE INDEX ix_audit_entity     ON audit_log(entity_type, entity_id)
    """,
    """
    CREATE TRIGGER audit_log_no_update BEFORE UPDATE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
    """,
    """
    CREATE TRIGGER audit_log_no_delete BEFORE DELETE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
    """,
    """
    CREATE TABLE settings (
      key        TEXT PRIMARY KEY,
      value_json TEXT NOT NULL,
      updated_by INTEGER REFERENCES users(id),
      updated_at TEXT NOT NULL
    )
    """,
)

# Specification section 6.4. Values are JSON.
DEFAULT_SETTINGS = {
    "review_confidence_threshold": "0.80",
    "amount_tolerance_minor": "0",
    "payment_window_days_before": "0",
    "payment_window_days_after": "90",
    "auto_match_min_score": "85",
    "auto_match_min_margin": "10",
    "supplier_similarity_min": "85",
    "require_approval_for_auto_matches": "false",
    "expect_receipts": "false",
    "round_amount_threshold_minor": "100000",
    "duplicate_payment_window_days": "7",
}


def upgrade() -> None:
    for statement in SCHEMA:
        op.execute(statement)
    now = utc_now()
    op.bulk_insert(
        sa.table("settings", sa.column("key"), sa.column("value_json"), sa.column("updated_at")),
        [
            {"key": key, "value_json": value, "updated_at": now}
            for key, value in DEFAULT_SETTINGS.items()
        ],
    )


def downgrade() -> None:
    for table in ("settings", "audit_log", "jobs", "documents", "batches", "users"):
        op.execute(f"DROP TABLE {table}")
