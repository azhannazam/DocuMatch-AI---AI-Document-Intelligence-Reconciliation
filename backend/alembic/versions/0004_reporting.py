"""Reporting and evaluation: exports, evaluation runs and their items.

The DDL is written out so that it can be compared with section 6.3 of the specification. The added
columns are described in docs/phase-4-contract.md, section 2.

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SCHEMA = (
    """
    CREATE TABLE exports (
      id            INTEGER PRIMARY KEY,
      batch_id      INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      format        TEXT NOT NULL CHECK (format IN ('XLSX','PDF')),
      file_path     TEXT,
      status        TEXT NOT NULL CHECK (status IN ('PENDING','READY','FAILED')),
      created_by    INTEGER NOT NULL REFERENCES users(id),
      created_at    TEXT NOT NULL,
      finished_at   TEXT,
      error_message TEXT
    )
    """,
    "CREATE INDEX ix_exports_batch ON exports(batch_id, created_at)",
    """
    CREATE TABLE eval_runs (
      id               INTEGER PRIMARY KEY,
      dataset_name     TEXT NOT NULL,
      dataset_version  TEXT NOT NULL,
      model_name       TEXT NOT NULL,
      prompt_version   TEXT NOT NULL,
      ocr_engine       TEXT NOT NULL,
      git_commit       TEXT,
      n_documents      INTEGER NOT NULL,
      metrics_json     TEXT,
      status           TEXT NOT NULL CHECK (status IN ('RUNNING','SUCCEEDED','FAILED')),
      started_at       TEXT NOT NULL,
      finished_at      TEXT,
      environment_json TEXT,
      error_message    TEXT
    )
    """,
    """
    CREATE TABLE eval_items (
      id           INTEGER PRIMARY KEY,
      eval_run_id  INTEGER NOT NULL REFERENCES eval_runs(id) ON DELETE CASCADE,
      metric_group TEXT NOT NULL CHECK (metric_group IN
                     ('INVOICE_NUMBER','TOTAL_AMOUNT','INVOICE_DATE','SUPPLIER_NAME',
                      'DUPLICATE_DETECTION','TRANSACTION_MATCHING','HUMAN_REVIEW')),
      item_key     TEXT NOT NULL,
      expected     TEXT,
      actual       TEXT,
      outcome      TEXT NOT NULL CHECK (outcome IN
                     ('CORRECT','INCORRECT','TP','FP','FN','TN','FLAGGED','NOT_FLAGGED'))
    )
    """,
    "CREATE INDEX ix_eval_items_run ON eval_items(eval_run_id, metric_group)",
)


def upgrade() -> None:
    for statement in SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("eval_items", "eval_runs", "exports"):
        op.execute(f"DROP TABLE {table}")
