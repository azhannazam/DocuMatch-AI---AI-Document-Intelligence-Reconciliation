from enum import StrEnum


class Role(StrEnum):
    ADMIN = "admin"
    REVIEWER = "reviewer"
    VIEWER = "viewer"


class BatchStatus(StrEnum):
    OPEN = "OPEN"
    PROCESSING = "PROCESSING"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    CLOSED = "CLOSED"


class DocType(StrEnum):
    INVOICE = "INVOICE"
    RECEIPT = "RECEIPT"
    BANK_STATEMENT = "BANK_STATEMENT"
    TRANSACTION_LISTING = "TRANSACTION_LISTING"
    UNKNOWN = "UNKNOWN"


class DocTypeSource(StrEnum):
    AUTO = "AUTO"
    USER = "USER"


class DocStatus(StrEnum):
    UPLOADED = "UPLOADED"
    QUEUED = "QUEUED"
    OCR_RUNNING = "OCR_RUNNING"
    EXTRACTING = "EXTRACTING"
    MAPPING_REQUIRED = "MAPPING_REQUIRED"
    EXTRACTED = "EXTRACTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"


class ActorType(StrEnum):
    USER = "USER"
    SYSTEM = "SYSTEM"
    AI = "AI"


class JobType(StrEnum):
    PROCESS_DOCUMENT = "PROCESS_DOCUMENT"
    RUN_MATCHING = "RUN_MATCHING"
    RUN_VALIDATION = "RUN_VALIDATION"
    GENERATE_EXPORT = "GENERATE_EXPORT"
    RUN_EVALUATION = "RUN_EVALUATION"


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TransactionSource(StrEnum):
    BANK_STATEMENT = "BANK_STATEMENT"
    TRANSACTION_LISTING = "TRANSACTION_LISTING"


class Direction(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class ReconciliationStatus(StrEnum):
    UNMATCHED = "UNMATCHED"
    SUGGESTED = "SUGGESTED"
    PARTIALLY_MATCHED = "PARTIALLY_MATCHED"
    RECONCILED = "RECONCILED"
    EXCLUDED = "EXCLUDED"


class EntityKind(StrEnum):
    INVOICE = "INVOICE"
    RECEIPT = "RECEIPT"
    BANK_TRANSACTION = "BANK_TRANSACTION"


class MatchOrigin(StrEnum):
    ENGINE = "ENGINE"
    MANUAL = "MANUAL"


class MatchingRunStatus(StrEnum):
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class ExceptionStatus(StrEnum):
    OPEN = "OPEN"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RESOLVED = "RESOLVED"
