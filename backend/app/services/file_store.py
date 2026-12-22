"""Files on disk, always inside the data directory and under generated names."""

import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from pathlib import Path

from app.errors import ApiError, ErrorCode

logger = logging.getLogger(__name__)

_FILES = "files"
_EXPORTS = "exports"
_EXPORT_PREFIX = "export"
_TRASH_PREFIX = "trash"
_TRASH_NAME = re.compile(rf"{_TRASH_PREFIX}-(\d+(?:-\d+)?)-[0-9a-f]{{32}}")
_UPLOAD_PREFIX = "upload"
_PAGES_PREFIX = "pages"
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


class PageSwap:
    """New page images that take the place of a document's old ones."""

    def __init__(self, root: Path, document_dir: Path) -> None:
        self._root = root
        self._document_dir = document_dir
        self._placed: Path | None = None

    def place(self, workspace: Path) -> str:
        """Move the images in and return their directory, relative to the data directory."""
        target = self._document_dir / workspace.name
        _rename(workspace, target)
        self._placed = target
        return target.relative_to(self._root).as_posix()

    def undo(self) -> None:
        if self._placed is not None:
            shutil.rmtree(self._placed, ignore_errors=True)

    def finish(self) -> None:
        if self._placed is None:
            return
        for directory in self._document_dir.glob(f"{_PAGES_PREFIX}-*"):
            if directory != self._placed:
                shutil.rmtree(directory, ignore_errors=True)


class FileStore:
    def __init__(self, data_dir: Path) -> None:
        self._root = data_dir.resolve()
        self.files_dir = self._root / _FILES
        self.exports_dir = self._root / _EXPORTS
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

    # --- Exports ---

    @staticmethod
    def export_path(batch_id: int, export_id: int, extension: str) -> str:
        """The path kept in the database, relative to the data directory."""
        return f"{_EXPORTS}/{batch_id}/{export_id}.{extension}"

    def write_temp(self, content: bytes) -> Path:
        """``content`` on disk under a temporary name, or nothing at all if writing fails."""
        path = self.temp_dir / f"{_EXPORT_PREFIX}-{uuid.uuid4().hex}"
        try:
            with path.open("xb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return path

    def place_export(self, temp_path: Path, stored_path: str) -> None:
        target = self._root / stored_path
        target.parent.mkdir(parents=True, exist_ok=True)
        _rename(temp_path, target)

    def locate_export(self, stored_path: str) -> Path | None:
        path = (self._root / stored_path).resolve()
        return path if path.is_relative_to(self.exports_dir) and path.is_file() else None

    def remove_export(self, stored_path: str) -> None:
        (self._root / stored_path).unlink(missing_ok=True)

    def remove_exports(self, batch_id: int) -> None:
        """Best effort; a file that is being downloaded goes at the next start."""
        shutil.rmtree(self.exports_dir / str(batch_id), ignore_errors=True)

    def recover_exports(self, kept: Collection[str]) -> None:
        """Clear up after a crash: unfinished files, and files that no ready export refers to."""
        for path in self.temp_dir.glob(f"{_EXPORT_PREFIX}-*"):
            path.unlink(missing_ok=True)
        if not self.exports_dir.exists():
            return
        for path in self.exports_dir.rglob("*"):
            if path.is_file() and path.relative_to(self._root).as_posix() not in kept:
                path.unlink(missing_ok=True)
        for directory in self.exports_dir.iterdir():
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()

    # --- Page images ---

    @contextmanager
    def page_workspace(self) -> Iterator[Path]:
        """An empty directory for new page images, removed afterwards unless it was placed."""
        directory = self.temp_dir / f"{_PAGES_PREFIX}-{uuid.uuid4().hex}"
        directory.mkdir()
        try:
            yield directory
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    @contextmanager
    def page_swap(self, batch_id: int, document_id: int) -> Iterator[PageSwap]:
        """Replace a document's page images together with its rows.

        Wrap this around the write transaction. Old images disappear once it has committed, new
        ones if it fails.
        """
        swap = PageSwap(self._root, self.document_dir(batch_id, document_id))
        try:
            yield swap
        except BaseException:
            swap.undo()
            raise
        swap.finish()

    def remove_unused_pages(self, used: Collection[str]) -> None:
        """Clear up after a crash. ``used`` holds the page directories that rows refer to."""
        for directory in self.files_dir.glob(f"*/*/{_PAGES_PREFIX}-*"):
            if directory.relative_to(self._root).as_posix() not in used:
                shutil.rmtree(directory, ignore_errors=True)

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
            elif path.name.startswith(_PAGES_PREFIX):
                shutil.rmtree(path, ignore_errors=True)
            elif (
                path.name.startswith(_UPLOAD_PREFIX)
                and time.time() - path.stat().st_mtime > _ABANDONED_AFTER_SECONDS
            ):
                path.unlink(missing_ok=True)
