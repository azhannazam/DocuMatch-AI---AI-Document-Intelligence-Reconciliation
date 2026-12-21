"""Files on disk, always inside the data directory and under generated names."""

import logging
import re
import shutil
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.errors import ApiError, ErrorCode

logger = logging.getLogger(__name__)

_FILES = "files"
_TRASH_PREFIX = "trash"
_TRASH_NAME = re.compile(rf"{_TRASH_PREFIX}-(\d+(?:-\d+)?)-[0-9a-f]{{32}}")
_UPLOAD_PREFIX = "upload"
_ABANDONED_AFTER_SECONDS = 24 * 3600
_RENAME_ATTEMPTS = 5
_RENAME_DELAY_SECONDS = 0.05


def _rename(source: Path, target: Path) -> None:
    """Rename, waiting briefly when Windows reports that a virus scanner or a download has the
    file open.
    """
    for attempt in range(1, _RENAME_ATTEMPTS + 1):
        try:
            source.replace(target)
        except PermissionError:
            if attempt == _RENAME_ATTEMPTS:
                raise
            time.sleep(_RENAME_DELAY_SECONDS)
        else:
            return


class Removal:
    """Directories moved aside while the transaction that deletes their rows is open."""

    def __init__(self, store: "FileStore") -> None:
        self._store = store
        self._moved: list[tuple[Path, Path]] = []

    def stage(self, directory: Path) -> None:
        if not directory.exists():
            return
        parts = directory.relative_to(self._store.files_dir).parts
        trash = self._store.temp_dir / "-".join([_TRASH_PREFIX, *parts, uuid.uuid4().hex])
        try:
            _rename(directory, trash)
        except PermissionError as error:
            raise ApiError(
                ErrorCode.INVALID_STATE_TRANSITION,
                "A file is being read at the moment. Try again shortly.",
            ) from error
        self._moved.append((directory, trash))

    def undo(self) -> None:
        for original, trash in self._moved:
            _rename(trash, original)

    def finish(self) -> None:
        for _, trash in self._moved:
            shutil.rmtree(trash, ignore_errors=True)


class FileStore:
    def __init__(self, data_dir: Path) -> None:
        self._root = data_dir.resolve()
        self.files_dir = self._root / _FILES
        self.temp_dir = self._root / "tmp"

    def prepare(self) -> None:
        self.files_dir.mkdir(parents=True, exist_ok=True)
        # Uploads are staged on the same volume as their destination, so that moving them into
        # place is an atomic rename.
        self.temp_dir.mkdir(exist_ok=True)

    def new_temp_path(self) -> Path:
        return self.temp_dir / f"{_UPLOAD_PREFIX}-{uuid.uuid4().hex}"

    def batch_dir(self, batch_id: int) -> Path:
        return self.files_dir / str(batch_id)

    def document_dir(self, batch_id: int, document_id: int) -> Path:
        return self.batch_dir(batch_id) / str(document_id)

    @staticmethod
    def stored_path(batch_id: int, document_id: int, sha256: str, extension: str) -> str:
        """The path kept in the database, relative to the data directory."""
        return f"{_FILES}/{batch_id}/{document_id}/{sha256}.{extension}"

    def place(self, temp_path: Path, stored_path: str) -> None:
        target = self._root / stored_path
        target.parent.mkdir(parents=True, exist_ok=True)
        _rename(temp_path, target)

    def discard(self, stored_path: str) -> None:
        """Remove a file that was placed for a transaction that then failed."""
        shutil.rmtree((self._root / stored_path).parent, ignore_errors=True)

    def locate(self, stored_path: str) -> Path | None:
        """The absolute path, or ``None`` if it is missing or outside the file directory."""
        path = (self._root / stored_path).resolve()
        return path if path.is_relative_to(self.files_dir) and path.is_file() else None

    @contextmanager
    def removal(self) -> Iterator[Removal]:
        """Delete directories together with their rows.

        Wrap this around the write transaction. Staged directories come back if it fails and
        are erased once it has committed.
        """
        removal = Removal(self)
        try:
            yield removal
        except BaseException:
            removal.undo()
            raise
        removal.finish()

    def recover(self, row_exists: Callable[[list[int]], bool]) -> None:
        """Clear up after a crash. ``row_exists`` receives [batch id] or [batch id, document id].

        A staged removal whose row survived is put back; everything else in the temporary
        directory is deleted, apart from recent uploads that may belong to a running process.
        """
        for path in self.temp_dir.iterdir():
            staged_removal = _TRASH_NAME.fullmatch(path.name)
            if staged_removal:
                ids = staged_removal[1].split("-")
                original = self.files_dir.joinpath(*ids)
                if row_exists([int(part) for part in ids]) and not original.exists():
                    logger.warning("interrupted_removal_restored")
                    original.parent.mkdir(parents=True, exist_ok=True)
                    _rename(path, original)
                else:
                    shutil.rmtree(path, ignore_errors=True)
            elif (
                path.name.startswith(_UPLOAD_PREFIX)
                and time.time() - path.stat().st_mtime > _ABANDONED_AFTER_SECONDS
            ):
                path.unlink(missing_ok=True)
