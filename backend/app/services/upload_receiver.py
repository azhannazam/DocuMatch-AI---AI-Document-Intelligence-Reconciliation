"""Streams a multipart upload to disk.

FastAPI's own form parsing has no per-file limit and runs before authentication, so the upload
route reads the request itself.
"""

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import anyio
from python_multipart.exceptions import FormParserError
from python_multipart.multipart import MultipartParser, parse_options_header
from starlette.concurrency import run_in_threadpool

from app.errors import ApiError, ErrorCode, invalid_field
from app.services.file_store import FileStore
from app.services.file_validation import FileKind, clean_filename, kind_of

_MAX_FIELD_BYTES = 1024
_FILES_FIELD = "files"
_TYPE_FIELD = "doc_type"


@dataclass(slots=True)
class ReceivedFile:
    filename: str
    kind: FileKind | None = None
    path: Path | None = None
    size: int = 0
    sha256: str = ""
    rejection: ApiError | None = None


@dataclass(slots=True)
class ReceivedForm:
    files: list[ReceivedFile] = field(default_factory=list)
    doc_type: str = "AUTO"


class _Receiver:
    """Parser callbacks. Blocking, so it runs in a worker thread."""

    def __init__(
        self, content_type: str, store: FileStore, max_file_bytes: int, max_files: int
    ) -> None:
        kind, options = parse_options_header(content_type)
        boundary = options.get(b"boundary")
        if kind != b"multipart/form-data" or not boundary:
            raise invalid_field("body", "must be multipart/form-data")
        self.form = ReceivedForm()
        self._store = store
        self._max_file_bytes = max_file_bytes
        self._max_files = max_files
        self._ended = False
        self._header_name = b""
        self._header_value = b""
        self._disposition = b""
        self._type_data: bytes | None = None
        self._file: ReceivedFile | None = None
        self._output: BinaryIO | None = None
        self._digest = hashlib.sha256()
        self._parser = MultipartParser(
            boundary,
            {
                "on_part_begin": self._part_begin,
                "on_header_field": self._header_field,
                "on_header_value": self._header_value_data,
                "on_header_end": self._header_end,
                "on_headers_finished": self._headers_finished,
                "on_part_data": self._part_data,
                "on_part_end": self._part_end,
                "on_end": self._end,
            },
        )

    def feed(self, chunk: bytes) -> None:
        try:
            self._parser.write(chunk)
        except FormParserError as error:
            raise invalid_field("body", "is not valid multipart/form-data") from error

    def finish(self) -> ReceivedForm:
        if not self._ended:
            raise invalid_field("body", "is incomplete")
        if not self.form.files:
            raise invalid_field(_FILES_FIELD, "at least one file is required")
        return self.form

    def close(self) -> None:
        """Delete whatever has not been moved into the file store."""
        if self._output is not None:
            self._output.close()
        for file in self.form.files:
            if file.path is not None:
                file.path.unlink(missing_ok=True)

    def _part_begin(self) -> None:
        self._disposition = b""

    def _header_field(self, data: bytes, start: int, end: int) -> None:
        self._header_name += data[start:end]

    def _header_value_data(self, data: bytes, start: int, end: int) -> None:
        self._header_value += data[start:end]

    def _header_end(self) -> None:
        if self._header_name.lower() == b"content-disposition":
            self._disposition = self._header_value
        self._header_name = self._header_value = b""

    def _headers_finished(self) -> None:
        _, options = parse_options_header(self._disposition)
        name = options.get(b"name", b"").decode("utf-8", "replace")
        if b"filename" in options:
            if name != _FILES_FIELD:
                raise invalid_field(name or "body", "is not an expected file field")
            self._open_file(options[b"filename"].decode("utf-8", "replace"))
        elif name == _TYPE_FIELD:
            self._type_data = b""
        else:
            raise invalid_field(name or "body", "is not an expected field")

    def _open_file(self, raw_name: str) -> None:
        if not raw_name:  # Browsers send this for a file input left empty.
            return
        if len(self.form.files) >= self._max_files:
            raise ApiError(
                ErrorCode.TOO_MANY_FILES, f"A batch can hold at most {self._max_files} files."
            )
        self._file = ReceivedFile(clean_filename(raw_name))
        self.form.files.append(self._file)
        try:
            self._file.kind = kind_of(self._file.filename)
        except ApiError as rejection:
            self._file.rejection = rejection
            return
        self._file.path = self._store.new_temp_path()
        self._digest = hashlib.sha256()
        self._output = self._file.path.open("xb")

    def _part_data(self, data: bytes, start: int, end: int) -> None:
        if self._type_data is not None:
            self._type_data += data[start:end]
            if len(self._type_data) > _MAX_FIELD_BYTES:
                raise invalid_field(_TYPE_FIELD, "is too long")
        elif self._file is not None and self._output is not None:
            self._file.size += end - start
            if self._file.size > self._max_file_bytes:
                # The rest of this file is skipped; later files are still received.
                self._reject_too_large(self._file)
                return
            chunk = memoryview(data)[start:end]
            self._digest.update(chunk)
            self._output.write(chunk)

    def _reject_too_large(self, file: ReceivedFile) -> None:
        file.rejection = ApiError(
            ErrorCode.FILE_TOO_LARGE,
            f"This file is larger than {self._max_file_bytes // (1024 * 1024)} MB.",
        )
        self._close_output()
        if file.path is not None:
            file.path.unlink(missing_ok=True)

    def _part_end(self) -> None:
        if self._type_data is not None:
            self.form.doc_type = self._type_data.decode("utf-8", "replace").strip()
            self._type_data = None
        elif self._file is not None:
            self._close_output()
            self._file.sha256 = self._digest.hexdigest()
            if self._file.size == 0 and self._file.rejection is None:
                self._file.rejection = ApiError(ErrorCode.CORRUPT_FILE, "This file is empty.")
            self._file = None

    def _close_output(self) -> None:
        if self._output is not None:
            self._output.close()
            self._output = None

    def _end(self) -> None:
        self._ended = True


@asynccontextmanager
async def receive_upload(
    stream: AsyncIterator[bytes],
    content_type: str,
    store: FileStore,
    *,
    max_file_bytes: int,
    max_files: int,
) -> AsyncIterator[ReceivedForm]:
    """Yield the received form. Temporary files are gone when the block ends."""
    receiver = _Receiver(content_type, store, max_file_bytes, max_files)
    try:
        async for chunk in stream:
            await run_in_threadpool(receiver.feed, chunk)
        yield receiver.finish()
    finally:
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(receiver.close)
