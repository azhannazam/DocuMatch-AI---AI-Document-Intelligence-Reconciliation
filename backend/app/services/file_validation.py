"""Checks that an uploaded file is what its extension claims, and is safe to keep."""

import codecs
import mmap
import re
import threading
import unicodedata
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

from app.errors import ApiError, ErrorCode

CSV_MIME = "text/csv"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SPREADSHEET_MIME_TYPES = {CSV_MIME, XLSX_MIME}

MAX_FILENAME_LENGTH = 200
MAX_IMAGE_PIXELS = 100_000_000
MAX_XLSX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_XLSX_ENTRIES = 10_000
MAX_XLSX_DIRECTORY_BYTES = 2 * 1024 * 1024
MAX_CONTENT_TYPES_BYTES = 1024 * 1024

# PDFium is not thread-safe. Decoding an image or testing a workbook is limited to one at a time
# as well, because each may need several hundred megabytes.
_pdfium_lock = threading.Lock()
_heavy_check_lock = threading.Lock()

_PDFIUM_PASSWORD_ERROR = 4
_READ_SIZE = 1024 * 1024
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGIC = b"PK\x03\x04"
_BINARY_MAGICS = (b"%PDF-", b"\x89PNG", b"\xff\xd8\xff", b"PK\x03\x04", b"PK\x05\x06", _OLE_MAGIC)
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
_DIRECTION_CONTROLS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_WORKBOOK_TYPE = b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
_MACRO_ENTRY = re.compile(r"vbaProject|^xl/macrosheets/", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class FileKind:
    extension: str
    mime_type: str
    check: Callable[[Path, int], int | None]
    """Raises ``ApiError``, or returns the page count if the format has pages."""


def clean_filename(raw: str) -> str:
    """A name fit for display and download headers. It is never used as a path."""
    name = unicodedata.normalize("NFC", raw.replace("\\", "/")).rsplit("/", 1)[-1]
    name = "".join(
        char for char in name if unicodedata.category(char) not in {"Cc", "Cs", "Zl", "Zp"}
    )
    name = _DIRECTION_CONTROLS.sub("", name).strip()
    if len(name) > MAX_FILENAME_LENGTH:
        suffix = Path(name).suffix[:20]
        name = name[: MAX_FILENAME_LENGTH - len(suffix)] + suffix
    return name or "unnamed"


def kind_of(filename: str) -> FileKind:
    """The expected type according to the extension."""
    kind = _KINDS.get(Path(filename).suffix.lower())
    if kind is None:
        raise ApiError(ErrorCode.UNSUPPORTED_FILE_TYPE, "Allowed: PDF, PNG, JPG, XLSX, CSV.")
    return kind


def _mismatch(expected: str) -> ApiError:
    return ApiError(ErrorCode.UNSUPPORTED_FILE_TYPE, f"The content of this file is not {expected}.")


def _corrupt(message: str) -> ApiError:
    return ApiError(ErrorCode.CORRUPT_FILE, message)


def _read_start(path: Path, size: int = 1024) -> bytes:
    with path.open("rb") as file:
        return file.read(size)


# --- PDF ---


def _check_pdf(path: Path, max_pages: int) -> int:
    if not _read_start(path).removeprefix(codecs.BOM_UTF8).lstrip().startswith(b"%PDF-"):
        raise _mismatch("a PDF")
    try:
        with _pdfium_lock, pdfium.PdfDocument(path) as document:
            pages = len(document)
            if pages:
                document[0].close()  # Loading a page exposes damage that counting does not.
    except pdfium.PdfiumError as error:
        if error.err_code == _PDFIUM_PASSWORD_ERROR:
            raise _corrupt(
                "This PDF is password-protected. Remove the password and upload it again."
            ) from error
        raise _corrupt("This PDF is damaged and cannot be opened.") from error
    if not pages:
        raise _corrupt("This PDF has no pages.")
    if pages > max_pages:
        raise ApiError(
            ErrorCode.TOO_MANY_PAGES, f"This PDF has {pages} pages. The limit is {max_pages}."
        )
    return pages


# --- Images ---


def _image_check(magic: bytes, formats: list[str], label: str) -> Callable[[Path, int], int]:
    def check(path: Path, _max_pages: int) -> int:
        if not _read_start(path).startswith(magic):
            raise _mismatch(label)
        too_large = ApiError(
            ErrorCode.FILE_TOO_LARGE,
            f"This image has more than {MAX_IMAGE_PIXELS // 1_000_000} megapixels.",
        )
        try:
            with _heavy_check_lock, Image.open(path, formats=formats) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise too_large
                # Lets JPEG decode at reduced size. The whole file is still read.
                image.draft("RGB", (max(1, image.width // 8), max(1, image.height // 8)))
                image.load()
        except Image.DecompressionBombError as error:
            raise too_large from error
        except (OSError, SyntaxError, ValueError, EOFError, zlib.error) as error:
            raise _corrupt("This image is damaged and cannot be opened.") from error
        return 1

    return check


# --- XLSX ---


def _check_xlsx(path: Path, _max_pages: int) -> None:
    start = _read_start(path)
    if start.startswith(_OLE_MAGIC) and _contains(path, "EncryptedPackage".encode("utf-16-le")):
        raise _corrupt(
            "This workbook is password-protected. Remove the password and upload it again."
        )
    if not start.startswith(_ZIP_MAGIC):
        raise _mismatch("an XLSX workbook")
    try:
        _check_zip_directory(path)
        with _heavy_check_lock, zipfile.ZipFile(path) as archive:
            _check_workbook(archive)
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, OSError) as error:
        raise _corrupt("This workbook is damaged and cannot be opened.") from error


def _contains(path: Path, needle: bytes) -> bool:
    with path.open("rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as content:
        return content.find(needle) >= 0


def _check_zip_directory(path: Path) -> None:
    """Limit the size of the file list before ``zipfile`` loads all of it into memory."""
    with path.open("rb") as file:
        size = file.seek(0, 2)
        file.seek(max(0, size - 65_557))
        tail = file.read()
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) < end + 22:
        raise zipfile.BadZipFile("no end record")
    directory_bytes = int.from_bytes(tail[end + 12 : end + 16], "little")
    # ZIP64 is for archives over 4 GB or 65,535 entries, neither of which is acceptable here.
    if directory_bytes > MAX_XLSX_DIRECTORY_BYTES or b"PK\x06\x07" in tail[:end]:
        raise _unpacked_too_large()


def _check_workbook(archive: zipfile.ZipFile) -> None:
    entries = archive.infolist()
    names = {entry.filename for entry in entries}
    # zipfile never yields more than the declared size, so this also bounds later reads.
    if (
        len(entries) > MAX_XLSX_ENTRIES
        or sum(entry.file_size for entry in entries) > MAX_XLSX_UNCOMPRESSED_BYTES
    ):
        raise _unpacked_too_large()
    if any(entry.flag_bits & 0x1 for entry in entries):
        raise _corrupt("This workbook is password-protected.")
    if "[Content_Types].xml" not in names:
        raise _mismatch("an XLSX workbook")
    with archive.open("[Content_Types].xml") as file:
        content_types = file.read(MAX_CONTENT_TYPES_BYTES)
    if b"macroEnabled" in content_types or any(_MACRO_ENTRY.search(name) for name in names):
        raise ApiError(ErrorCode.UNSUPPORTED_FILE_TYPE, "Workbooks with macros are not accepted.")
    has_workbook = any(re.fullmatch(r"xl/workbook\d*\.xml", name) for name in names)
    if _WORKBOOK_TYPE not in content_types or not has_workbook:
        raise _mismatch("an XLSX workbook")
    if archive.testzip() is not None:
        raise _corrupt("This workbook is damaged and cannot be opened.")


def _unpacked_too_large() -> ApiError:
    return ApiError(ErrorCode.FILE_TOO_LARGE, "This workbook is too large when unpacked.")


# --- CSV ---


def _check_csv(path: Path, _max_pages: int) -> None:
    start = _read_start(path)
    if start.startswith(_BINARY_MAGICS):
        raise _mismatch("CSV text")
    if start.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ["utf-16"]
    else:
        encodings = ["utf-8-sig", "cp1252"]  # Excel's "CSV" option writes the Windows code page.
    for encoding in encodings:
        try:
            has_text = _scan_text(path, encoding)
        except UnicodeDecodeError:
            continue
        if not has_text:
            raise _corrupt("This file is empty.")
        return
    raise _mismatch("CSV text")


def _scan_text(path: Path, encoding: str) -> bool:
    """Whether there is anything but white space. Raises on undecodable or binary content."""
    decoder = codecs.getincrementaldecoder(encoding)()
    has_text = False
    with path.open("rb") as file:
        while True:
            chunk = file.read(_READ_SIZE)
            text = decoder.decode(chunk, final=not chunk)
            if _CONTROL_CHARACTERS.search(text):
                raise _mismatch("CSV text")
            has_text = has_text or bool(text.strip())
            if not chunk:
                return has_text


_JPEG = FileKind("jpg", "image/jpeg", _image_check(b"\xff\xd8\xff", ["JPEG", "MPO"], "a JPG image"))
_KINDS = {
    ".pdf": FileKind("pdf", "application/pdf", _check_pdf),
    ".png": FileKind(
        "png", "image/png", _image_check(b"\x89PNG\r\n\x1a\n", ["PNG"], "a PNG image")
    ),
    ".jpg": _JPEG,
    ".jpeg": _JPEG,
    ".xlsx": FileKind("xlsx", XLSX_MIME, _check_xlsx),
    ".csv": FileKind("csv", CSV_MIME, _check_csv),
}
