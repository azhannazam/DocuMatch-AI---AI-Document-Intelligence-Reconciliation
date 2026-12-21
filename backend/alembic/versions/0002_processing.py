"""Document processing: pages, extraction runs, invoices, receipts, bank transactions and mappings.

The DDL is written out so that it can be compared with section 6.3 of the specification. The added
columns and the index on ``cross_source_twin_id`` are not in it (see docs/phase-2-contract.md).

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    ("documents", "version", "INTEGER NOT NULL DEFAULT 1"),
    ("documents", "issues_json", "TEXT"),
    ("batches", "date_order", "TEXT CHECK (date_order IN ('DMY','MDY'))"),
)

SCHEMA = (
    """
    CREATE TABLE document_pages (
      id                   INTEGER PRIMARY KEY,
      document_id          INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
      page_number          INTEGER NOT NULL CHECK (page_number >= 1),
      image_path           TEXT,
      text_source          TEXT    NOT NULL CHECK (text_source IN ('TEXT_LAYER','OCR')),
      ocr_engine           TEXT    CHECK (ocr_engine IN ('PADDLEOCR','TESSERACT')),
      page_text            TEXT    NOT NULL DEFAULT '',
      tokens_json          TEXT,
      mean_confidence      REAL    CHECK (mean_confidence BETWEEN 0 AND 1),
      UNIQUE (document_id, page_number)
    )
    """,
    """
    CREATE TABLE extraction_runs (
      id              INTEGER PRIMARY KEY,
      document_id     INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
      model_name      TEXT    NOT NULL,
      prompt_version  TEXT    NOT NULL,
      schema_version  TEXT    NOT NULL,
      attempt         INTEGER NOT NULL DEFAULT 1,
      status          TEXT    NOT NULL
                      CHECK (status IN ('SUCCESS','INVALID_JSON','SCHEMA_ERROR','LLM_ERROR',
                                        'TIMEOUT')),
      raw_response    TEXT,
      parsed_json     TEXT,
      error_detail    TEXT,
      duration_ms     INTEGER,
      is_current      INTEGER NOT NULL DEFAULT 0 CHECK (is_current IN (0,1)),
      created_at      TEXT    NOT NULL
    )
    """,
    """
    CREATE INDEX ix_extraction_runs_doc ON extraction_runs(document_id, is_current)
    """,
    """
    CREATE TABLE invoices (
      id                    INTEGER PRIMARY KEY,
      document_id           INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
      batch_id              INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      invoice_number        TEXT,
      invoice_number_norm   TEXT,
      supplier_name         TEXT,
      supplier_name_norm    TEXT,
      supplier_tax_id       TEXT,
      supplier_address      TEXT,
      invoice_date          TEXT,
      due_date              TEXT,
      currency              TEXT CHECK (currency IS NULL OR length(currency) = 3),
      subtotal_minor        INTEGER,
      tax_minor             INTEGER,
      total_minor           INTEGER CHECK (total_minor IS NULL OR total_minor >= 0),
      po_number             TEXT,
      reconciliation_status TEXT NOT NULL DEFAULT 'UNMATCHED'
                            CHECK (reconciliation_status IN
                              ('UNMATCHED','SUGGESTED','PARTIALLY_MATCHED','RECONCILED','EXCLUDED'))
    )
    """,
    """
    CREATE INDEX ix_invoices_batch_status ON invoices(batch_id, reconciliation_status)
    """,
    """
    CREATE INDEX ix_invoices_number_norm  ON invoices(batch_id, invoice_number_norm)
    """,
    """
    CREATE INDEX ix_invoices_supplier     ON invoices(batch_id, supplier_name_norm)
    """,
    """
    CREATE INDEX ix_invoices_total        ON invoices(batch_id, total_minor)
    """,
    """
    CREATE TABLE invoice_line_items (
      id           INTEGER PRIMARY KEY,
      invoice_id   INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
      line_no      INTEGER NOT NULL,
      description  TEXT,
      quantity     REAL,
      unit_price_minor INTEGER,
      amount_minor INTEGER,
      UNIQUE (invoice_id, line_no)
    )
    """,
    """
    CREATE TABLE receipts (
      id                    INTEGER PRIMARY KEY,
      document_id           INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
      batch_id              INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      receipt_number        TEXT,
      payee_name            TEXT,
      payee_name_norm       TEXT,
      payment_date          TEXT,
      amount_minor          INTEGER CHECK (amount_minor IS NULL OR amount_minor >= 0),
      currency              TEXT CHECK (currency IS NULL OR length(currency) = 3),
      payment_method        TEXT,
      reference_text        TEXT,
      referenced_invoice_number_norm TEXT,
      reconciliation_status TEXT NOT NULL DEFAULT 'UNMATCHED'
                            CHECK (reconciliation_status IN
                              ('UNMATCHED','SUGGESTED','RECONCILED','EXCLUDED'))
    )
    """,
    """
    CREATE INDEX ix_receipts_batch ON receipts(batch_id, reconciliation_status)
    """,
    """
    CREATE INDEX ix_receipts_amount ON receipts(batch_id, amount_minor)
    """,
    """
    CREATE TABLE bank_transactions (
      id                    INTEGER PRIMARY KEY,
      document_id           INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
      batch_id              INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
      source_type           TEXT    NOT NULL
                            CHECK (source_type IN ('BANK_STATEMENT','TRANSACTION_LISTING')),
      line_no               INTEGER NOT NULL,
      txn_date              TEXT    NOT NULL,
      value_date            TEXT,
      description           TEXT    NOT NULL DEFAULT '',
      reference             TEXT,
      reference_norm        TEXT,
      counterparty_name     TEXT,
      counterparty_name_norm TEXT,
      direction             TEXT    NOT NULL CHECK (direction IN ('DEBIT','CREDIT')),
      amount_minor          INTEGER NOT NULL CHECK (amount_minor > 0),
      currency              TEXT    NOT NULL CHECK (length(currency) = 3),
      balance_minor         INTEGER,
      allocated_minor       INTEGER NOT NULL DEFAULT 0 CHECK (allocated_minor >= 0),
      reconciliation_status TEXT    NOT NULL DEFAULT 'UNMATCHED'
                            CHECK (reconciliation_status IN
                              ('UNMATCHED','SUGGESTED','PARTIALLY_MATCHED','RECONCILED','EXCLUDED')),
      cross_source_twin_id  INTEGER REFERENCES bank_transactions(id),
      UNIQUE (document_id, line_no),
      CHECK (allocated_minor <= amount_minor)
    )
    """,
    """
    CREATE INDEX ix_bt_batch_status ON bank_transactions(batch_id, reconciliation_status)
    """,
    """
    CREATE INDEX ix_bt_amount       ON bank_transactions(batch_id, direction, amount_minor)
    """,
    """
    CREATE INDEX ix_bt_date         ON bank_transactions(batch_id, txn_date)
    """,
    """
    CREATE INDEX ix_bt_reference    ON bank_transactions(batch_id, reference_norm)
    """,
    """
    CREATE TABLE field_values (
      id              INTEGER PRIMARY KEY,
      entity_type     TEXT NOT NULL CHECK (entity_type IN ('INVOICE','RECEIPT','BANK_TRANSACTION')),
      entity_id       INTEGER NOT NULL,
      field_name      TEXT NOT NULL,
      ai_value        TEXT,
      final_value     TEXT,
      confidence      REAL CHECK (confidence BETWEEN 0 AND 1),
      is_grounded     INTEGER CHECK (is_grounded IN (0,1)),
      page_number     INTEGER,
      bbox_json       TEXT,
      was_corrected   INTEGER NOT NULL DEFAULT 0 CHECK (was_corrected IN (0,1)),
      corrected_by    INTEGER REFERENCES users(id),
      corrected_at    TEXT,
      UNIQUE (entity_type, entity_id, field_name)
    )
    """,
    """
    CREATE TABLE column_mapping_profiles (
      id          INTEGER PRIMARY KEY,
      name        TEXT NOT NULL UNIQUE,
      header_signature TEXT NOT NULL,
      mapping_json TEXT NOT NULL,
      date_format TEXT,
      amount_style TEXT
                   CHECK (amount_style IN ('SIGNED','DEBIT_CREDIT_COLUMNS','AMOUNT_PLUS_TYPE')),
      created_by  INTEGER REFERENCES users(id),
      created_at  TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX ix_bt_twin ON bank_transactions(cross_source_twin_id)
    """,
)


def upgrade() -> None:
    # SQLite adds a column in place, so existing rows and the tables that refer to them are not
    # touched. Alembic's batch mode would rebuild the table and trigger ON DELETE CASCADE.
    for table, column, definition in NEW_COLUMNS:
        op.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for statement in SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in (
        "column_mapping_profiles",
        "field_values",
        "bank_transactions",
        "receipts",
        "invoice_line_items",
        "invoices",
        "extraction_runs",
        "document_pages",
    ):
        op.execute(f"DROP TABLE {table}")
    for table, column, _ in reversed(NEW_COLUMNS):
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
