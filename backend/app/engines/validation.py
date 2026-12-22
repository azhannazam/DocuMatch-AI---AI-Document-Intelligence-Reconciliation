"""What is wrong or missing in a batch (specification 9.7 to 9.9, contract section 2)."""

from collections.abc import Iterator
from datetime import date

from app.engines.duplicates import find_duplicates
from app.engines.suspicious import Ledger, find_suspicious
from app.engines.types import (
    DocumentFact,
    EngineConfig,
    ExceptionType,
    Finding,
    GroupFact,
    InvoiceFact,
    MatchStatus,
    Severity,
    SubjectType,
    ValidationInput,
)
from app.pipelines.normalise import EARLIEST_YEAR, minor_to_text

_DECIDED = (MatchStatus.AUTO_MATCHED, MatchStatus.APPROVED)
_STATEMENTS = ("BANK_STATEMENT", "TRANSACTION_LISTING")
# Reasons of app.pipelines.normalise for dates that cannot be right.
_BAD_DATE = ("The date is ", "This date does not exist")
_DATE_FIELDS = ("invoice_date", "due_date", "payment_date")
_LONGEST_TERM_DAYS = 366


def validate(data: ValidationInput, config: EngineConfig) -> tuple[Finding, ...]:
    invoices = {invoice.document_id: invoice for invoice in data.invoices}
    findings = [
        finding
        for document in data.documents
        for finding in validate_document(document, invoices.get(document.id), data.currency)
    ]
    findings += find_duplicates(data.invoices, data.texts)
    if data.has_matching:
        ledger = Ledger(data, config)
        findings += _group_findings(ledger)
        findings += find_suspicious(ledger)
    unique = {finding.dedupe_key: finding for finding in findings}
    return tuple(sorted(unique.values(), key=lambda f: (f.rule_code, f.subject_id, f.dedupe_key)))


def validate_document(
    document: DocumentFact, invoice: InvoiceFact | None, currency: str
) -> tuple[Finding, ...]:
    return tuple(_document_findings(document, invoice, currency))


def _document_finding(
    document: DocumentFact,
    kind: ExceptionType,
    rule: str,
    severity: Severity,
    message: str,
    evidence: dict[str, object],
) -> Finding:
    return Finding(
        kind, rule, severity, SubjectType.DOCUMENT, document.id, f"{rule}:{document.id}",
        message, evidence,
    )  # fmt: skip


def _document_findings(
    document: DocumentFact, invoice: InvoiceFact | None, currency: str
) -> Iterator[Finding]:
    name = document.filename
    if document.status == "NEEDS_REVIEW":
        reasons = [*document.issues, *document.field_issues.values()]
        reason = f" {reasons[0]}" if reasons else ""
        more = f" ({len(reasons) - 1} more notes)" if len(reasons) > 1 else ""
        yield _document_finding(
            document, ExceptionType.LOW_CONFIDENCE_EXTRACTION, "DOC-1", Severity.MEDIUM,
            f"{name} needs review.{reason}{more}",
            {"issues": list(document.issues), "field_issues": dict(document.field_issues)},
        )  # fmt: skip
    if document.status == "FAILED" and document.error_code != "CANCELLED":
        yield _document_finding(
            document, ExceptionType.EXTRACTION_FAILED, "DOC-2", Severity.HIGH,
            f"{name} could not be read. {document.error_message or ''}".strip(),
            {"error_code": document.error_code},
        )  # fmt: skip
    if document.arithmetic_issues:
        is_statement = document.doc_type in _STATEMENTS
        yield _document_finding(
            document, ExceptionType.ARITHMETIC_MISMATCH, "ARI-2" if is_statement else "ARI-1",
            Severity.HIGH if is_statement else Severity.MEDIUM,
            f"{name}: {document.arithmetic_issues[0]}",
            {"issues": list(document.arithmetic_issues)},
        )  # fmt: skip
    others = set(document.other_currencies)
    if invoice is not None and invoice.currency != currency:
        others.add(invoice.currency)
    if others:
        listed = ", ".join(sorted(others))
        yield _document_finding(
            document, ExceptionType.CURRENCY_MISMATCH, "CUR-1", Severity.MEDIUM,
            f"{name} is in {listed}, but the batch is in {currency}. Amounts are never converted.",
            {"currencies": sorted(others)},
        )  # fmt: skip
    problem = _date_problem(document, invoice)
    if problem:
        dates = (
            {"invoice_date": invoice.invoice_date, "due_date": invoice.due_date} if invoice else {}
        )
        yield _document_finding(
            document, ExceptionType.DATE_ANOMALY, "DAT-1", Severity.LOW, f"{name}: {problem}",
            dates | {"problem": problem},
        )  # fmt: skip


def _date_problem(document: DocumentFact, invoice: InvoiceFact | None) -> str | None:
    for field in _DATE_FIELDS:
        issue = document.field_issues.get(field, "")
        if any(reason in issue for reason in _BAD_DATE):
            return issue
    if invoice is None:
        return None
    for value in (invoice.invoice_date, invoice.due_date):
        if value and int(value[:4]) < EARLIEST_YEAR:
            return f"The date {value} is before {EARLIEST_YEAR}."
    if invoice.invoice_date and invoice.due_date:
        if invoice.due_date < invoice.invoice_date:
            return (
                f"The due date {invoice.due_date} is before the invoice date "
                f"{invoice.invoice_date}."
            )
        term = date.fromisoformat(invoice.due_date) - date.fromisoformat(invoice.invoice_date)
        if term.days > _LONGEST_TERM_DAYS:
            return f"The due date {invoice.due_date} is more than a year after the invoice date."
    return None


# --- Matches ---


def _group_findings(ledger: Ledger) -> Iterator[Finding]:
    data, config = ledger.data, ledger.config
    for group in data.groups:
        yield from _amount_mismatch(ledger, group)
    in_groups = set(ledger.groups_of_invoice)
    for invoice in sorted(data.invoices, key=lambda item: item.id):
        if invoice.id in in_groups or (
            invoice.total_minor is not None and invoice.total_minor <= 0
        ):
            continue
        due = invoice.due_date
        if due and data.period_end and due > data.period_end:
            continue
        total = (
            minor_to_text(invoice.total_minor) if invoice.total_minor is not None else "no total"
        )
        yield Finding(
            ExceptionType.MISSING_PAYMENT, "MIS-1", Severity.MEDIUM, SubjectType.INVOICE,
            invoice.id, f"MIS-1:{invoice.id}",
            f"No payment was found for invoice {invoice.number or 'without a number'} of "
            f"{invoice.supplier or 'an unknown supplier'} ({total}, due {due or 'date unknown'}).",
            {"total_minor": invoice.total_minor, "due_date": due},
        )  # fmt: skip
    for line in ledger.payments:
        if line.id in ledger.groups_of_line:
            if config.expect_receipts:
                yield from _missing_receipt(ledger, line.id)
            continue
        name = ledger.counterparty(line)
        if not name or ledger.is_charge(line):
            continue
        yield Finding(
            ExceptionType.MISSING_INVOICE, "MIS-2", Severity.MEDIUM, SubjectType.BANK_TRANSACTION,
            line.id, f"MIS-2:{line.id}",
            f"No invoice was found for the payment of {minor_to_text(line.amount_minor)} on "
            f"{line.txn_date} to {name}.",
            {"amount_minor": line.amount_minor, "txn_date": line.txn_date,
             "description": line.description},
        )  # fmt: skip


def _amount_mismatch(ledger: Ledger, group: GroupFact) -> Iterator[Finding]:
    """AMT-1: what the payments bring against what the invoices still owe after other matches."""

    def elsewhere(groups: list[GroupFact], kind: str, key: int) -> int:
        """Allocated to this invoice or payment by the other decided matches."""
        return sum(
            getattr(other, kind)[key]
            for other in groups
            if other.id != group.id and other.status in _DECIDED
        )

    owed = 0
    for key in group.invoices:
        total = ledger.invoices[key].total_minor
        if total is None:
            return
        owed += total - elsewhere(ledger.groups_of_invoice[key], "invoices", key)
    paid = sum(
        ledger.transactions[key].amount_minor
        - elsewhere(ledger.groups_of_line[key], "transactions", key)
        for key in group.transactions
    )
    difference = paid - owed
    if abs(difference) <= ledger.config.amount_tolerance_minor:
        return
    single = len(group.invoices) == 1
    side = "more" if difference > 0 else "less"
    invoices = "the invoice" if single else "the invoices"
    used = sum(group.transactions.values())
    if difference > 0 and used < paid:
        # A person gave this match only part of the payment: say so, not "was paid".
        message = (
            f"{minor_to_text(used)} of the {minor_to_text(paid)} paid is used for {invoices}; "
            f"{minor_to_text(paid - used)} of the payment is not used by any match."
        )
    else:
        message = (
            f"{minor_to_text(paid)} was paid, {minor_to_text(abs(difference))} {side} than the "
            f"{minor_to_text(owed)} {invoices} still {'owes' if single else 'owe'}."
        )
    yield Finding(
        ExceptionType.AMOUNT_MISMATCH, "AMT-1", Severity.HIGH, SubjectType.MATCH_GROUP, group.id,
        f"AMT:{group.pair_key}",
        message,
        {"paid_minor": paid, "owed_minor": owed, "difference_minor": difference},
        SubjectType.INVOICE if single else None, next(iter(group.invoices)) if single else None,
    )  # fmt: skip


def _missing_receipt(ledger: Ledger, line_id: int) -> Iterator[Finding]:
    """MIS-3: a reconciled payment without a receipt, when receipts are expected."""
    line = ledger.transactions[line_id]
    groups = ledger.groups_of_line[line_id]
    decided = sum(group.transactions[line_id] for group in groups if group.status in _DECIDED)
    if decided < line.amount_minor - ledger.config.amount_tolerance_minor:
        return
    if any(group.receipt_ids for group in groups):
        return
    yield Finding(
        ExceptionType.MISSING_RECEIPT, "MIS-3", Severity.LOW, SubjectType.BANK_TRANSACTION,
        line.id, f"MIS-3:{line.id}",
        f"The payment of {minor_to_text(line.amount_minor)} on {line.txn_date} has no receipt.",
        {"amount_minor": line.amount_minor, "txn_date": line.txn_date},
    )  # fmt: skip
