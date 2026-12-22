"""Reading a dataset version: its documents, the ground truth about them and the manifest.

Layout (Phase 4 contract, section 5.1): ``<version>/documents/...``, ``<version>/ground_truth.json``
and, optionally, ``<version>/manifest.json`` with the SHA-256 of every file.
"""

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, Strict, StringConstraints, ValidationError

from app.pipelines.types import DateOrder

GROUND_TRUTH = "ground_truth.json"
MANIFEST = "manifest.json"
DOCUMENTS = "documents"
_SHOWN_PROBLEMS = 5
# A folder name of EVAL_DATASET_DIR: no separators, drive letters or leading dots, so that a
# version can never point outside the dataset folder.
VERSION_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,49}$"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
# Minor units: "120.00" is a mistake, not 120.
Minor = Annotated[int, Strict()]


class DatasetError(Exception):
    """The dataset cannot be used. The message says what is wrong and where."""


class _Model(BaseModel):
    # The generator may record more than is compared, such as the template of an invoice.
    model_config = ConfigDict(extra="ignore", frozen=True)


class TrueInvoice(_Model):
    invoice_number: Text
    supplier_name: Text
    invoice_date: date
    due_date: date | None = None
    currency: str | None = None
    subtotal_minor: Minor | None = None
    tax_minor: Minor | None = None
    total_minor: Minor = Field(ge=0)


class TrueTransaction(_Model):
    key: Text
    txn_date: date
    direction: Literal["DEBIT", "CREDIT"]
    amount_minor: Minor = Field(gt=0)
    description: str = ""
    same_payment_as: str | None = None


class TrueDocument(_Model):
    file: Text
    doc_type: Literal["INVOICE", "RECEIPT", "BANK_STATEMENT", "TRANSACTION_LISTING"]
    invoice: TrueInvoice | None = None
    receipt: dict[str, Any] | None = None
    transactions: tuple[TrueTransaction, ...] = ()


class DuplicatePair(_Model):
    files: tuple[Text, Text]
    kind: str = ""


class Allocation(_Model):
    invoice: Text
    amount_minor: Minor = Field(gt=0)


class Payment(_Model):
    key: Text
    transactions: tuple[Text, ...] = Field(min_length=1)
    kind: Literal["EXACT", "FEE_REDUCED", "MULTI_INVOICE", "SPLIT"]
    allocations: tuple[Allocation, ...] = Field(min_length=1)


class BatchFacts(_Model):
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    period_start: date | None = None
    period_end: date | None = None
    date_order: DateOrder | None = None


class GroundTruth(_Model):
    dataset_name: Text
    dataset_version: Text
    batch: BatchFacts
    documents: tuple[TrueDocument, ...] = Field(min_length=1)
    duplicate_pairs: tuple[DuplicatePair, ...] = ()
    payments: tuple[Payment, ...] = ()

    def invoices(self) -> dict[str, TrueInvoice]:
        return {doc.file: doc.invoice for doc in self.documents if doc.invoice is not None}

    def payment_of_transaction(self) -> dict[str, str]:
        return {key: payment.key for payment in self.payments for key in payment.transactions}

    def payments_of_invoice(self) -> dict[str, frozenset[str]]:
        """Every invoice, with the payments that pay it; none for a duplicate copy or an unpaid
        invoice.
        """
        paid: dict[str, set[str]] = {file: set() for file in self.invoices()}
        for payment in self.payments:
            for allocation in payment.allocations:
                paid[allocation.invoice].add(payment.key)
        return {file: frozenset(keys) for file, keys in paid.items()}


@dataclass(frozen=True, slots=True)
class Dataset:
    root: Path
    truth: GroundTruth

    @property
    def version(self) -> str:
        return self.root.name

    def path_of(self, file: str) -> Path:
        return self.root / DOCUMENTS / file


@dataclass(frozen=True, slots=True)
class DatasetInfo:
    version: str
    documents: int
    available: bool
    problem: str | None


def dataset_folder(base: Path, version: str) -> Path:
    """The folder of ``version`` under ``base``. Raises ``DatasetError`` for a name that could
    lead elsewhere, such as ``../x``, ``C:/x`` or an absolute path.
    """
    if not re.fullmatch(VERSION_PATTERN, version):
        raise DatasetError(
            f'"{version}" is not a dataset version. Use the name of a folder in the dataset '
            "directory (EVAL_DATASET_DIR), such as v1."
        )
    return base / version


def load_dataset(root: Path, *, verify_files: bool = True) -> Dataset:
    """Read and check a dataset version. ``verify_files`` also compares every file with the
    manifest, which reads them all.
    """
    path = root / GROUND_TRUTH
    shown = _shown(root, GROUND_TRUTH)
    if not path.is_file():
        raise DatasetError(f"{shown} is missing. Generate the dataset first.")
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:  # Decoding and JSON errors are ValueErrors.
        raise DatasetError(f"{shown} cannot be read: {_reason(error)}") from error
    try:
        truth = GroundTruth.model_validate(content)
    except ValidationError as error:
        raise DatasetError(f"{shown} is not valid: {_describe(error)}") from error
    problems = _reference_problems(truth)
    dataset = Dataset(root, truth)
    problems += [
        f'"{doc.file}" is missing from {DOCUMENTS}/'
        for doc in truth.documents
        if _is_safe(doc.file) and not dataset.path_of(doc.file).is_file()
    ]
    if problems:
        raise DatasetError(f"{shown} is not valid: {_join(problems)}")
    if verify_files:
        _verify_manifest(dataset)
    return dataset


def list_datasets(base: Path) -> list[DatasetInfo]:
    """Every version under ``base``, newest first, with whether it can be used."""
    if not base.is_dir():
        return []
    found = []
    for folder in sorted(base.iterdir(), key=_version_key, reverse=True):
        if not folder.is_dir():
            continue
        try:
            dataset = load_dataset(folder, verify_files=False)
        except DatasetError as error:
            found.append(DatasetInfo(folder.name, 0, available=False, problem=str(error)))
        else:
            documents = len(dataset.truth.documents)
            found.append(DatasetInfo(folder.name, documents, available=True, problem=None))
    return found


def _version_key(path: Path) -> list[tuple[int, int | str]]:
    """v2 before v10, as people count."""
    return [
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", path.name)
        if part
    ]


def _is_safe(file: str) -> bool:
    """A path inside the documents folder, written with forward slashes."""
    path = PurePosixPath(file)
    return (
        not path.is_absolute() and ".." not in path.parts and "\\" not in file and ":" not in file
    )


def _reference_problems(truth: GroundTruth) -> list[str]:
    problems = [
        f'"{doc.file}" is not a path inside {DOCUMENTS}/'
        for doc in truth.documents
        if not _is_safe(doc.file)
    ]
    files = Counter(doc.file for doc in truth.documents)
    problems += [f'"{file}" is listed {count} times' for file, count in files.items() if count > 1]
    for doc in truth.documents:
        if doc.doc_type == "INVOICE" and doc.invoice is None:
            problems.append(f'"{doc.file}" is an invoice without "invoice" values')
        if doc.transactions and doc.doc_type not in {"BANK_STATEMENT", "TRANSACTION_LISTING"}:
            problems.append(f'"{doc.file}" has transactions but is a {doc.doc_type}')

    keys = Counter(line.key for doc in truth.documents for line in doc.transactions)
    problems += [f'transaction "{key}" is listed {n} times' for key, n in keys.items() if n > 1]
    for doc in truth.documents:
        problems += [
            f'transaction "{line.key}" names an unknown transaction "{line.same_payment_as}"'
            for line in doc.transactions
            if line.same_payment_as is not None and line.same_payment_as not in keys
        ]

    invoices = truth.invoices()
    for pair in truth.duplicate_pairs:
        first, second = pair.files
        if first == second:
            problems.append(f'duplicate pair "{first}" names the same file twice')
        problems += [
            f'duplicate pair names "{file}", which is not an invoice'
            for file in pair.files
            if file not in invoices
        ]

    payments = Counter(payment.key for payment in truth.payments)
    problems += [f'payment "{key}" is listed {n} times' for key, n in payments.items() if n > 1]
    used = Counter(key for payment in truth.payments for key in payment.transactions)
    problems += [f'transaction "{key}" is in {n} payments' for key, n in used.items() if n > 1]
    for payment in truth.payments:
        problems += [
            f'payment "{payment.key}" names an unknown transaction "{key}"'
            for key in payment.transactions
            if key not in keys
        ]
        problems += [
            f'payment "{payment.key}" pays "{item.invoice}", which is not an invoice'
            for item in payment.allocations
            if item.invoice not in invoices
        ]
    return problems


def _verify_manifest(dataset: Dataset) -> None:
    path = dataset.root / MANIFEST
    shown = _shown(dataset.root, MANIFEST)
    if not path.is_file():
        return
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        listed: dict[str, str] = dict(manifest["files"])
    # Decoding and JSON errors are ValueErrors.
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise DatasetError(f"{shown} cannot be read: {_reason(error)}") from error
    truth = dataset.truth
    if manifest.get("dataset_version", truth.dataset_version) != truth.dataset_version:
        raise DatasetError(f"{shown} belongs to another version of the dataset.")
    changed = []
    for name, digest in listed.items():
        if not _is_safe(name):
            changed.append(name)
            continue
        # Paths may be given from the version folder or from the documents folder.
        file = dataset.root / name
        if not file.is_file():
            file = dataset.path_of(name)
        if not file.is_file() or _sha256(file) != str(digest).lower():
            changed.append(name)
    if changed:
        raise DatasetError(
            f"These files are missing or differ from {MANIFEST}: {_join(changed)}. "
            "Generate the dataset again."
        )


def _shown(root: Path, name: str) -> str:
    """A file of a version as people should see it: relative to the dataset directory, such as
    ``v8/ground_truth.json``. Messages reach the browser, which must not learn server paths.
    """
    return f"{root.name}/{name}"


def _reason(error: Exception) -> str:
    """Why a file could not be read, without the path that an ``OSError`` carries."""
    if isinstance(error, OSError):
        return error.strerror or type(error).__name__
    if isinstance(error, KeyError):
        return f"{error} is missing"
    return str(error)


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _describe(error: ValidationError) -> str:
    problems = [
        f"{'.'.join(str(part) for part in issue['loc']) or 'the file'}: {issue['msg']}"
        for issue in error.errors()
    ]
    return _join(problems)


def _join(problems: list[str]) -> str:
    shown = "; ".join(problems[:_SHOWN_PROBLEMS])
    more = len(problems) - _SHOWN_PROBLEMS
    return f"{shown}; and {more} more" if more > 0 else shown
