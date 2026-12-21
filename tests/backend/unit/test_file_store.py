import os
import time
import uuid
from pathlib import Path

import pytest

from app.errors import ApiError
from app.services import file_store
from app.services.file_store import FileStore


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    store = FileStore(tmp_path / "data")
    store.prepare()
    return store


def put(store: FileStore, batch_id: int, document_id: int) -> str:
    temp = store.new_temp_path()
    temp.write_bytes(b"content")
    stored = store.stored_path(batch_id, document_id, "a" * 64, "pdf")
    store.place(temp, stored)
    return stored


def test_locate_stays_inside_the_file_directory(store: FileStore, tmp_path: Path) -> None:
    stored = put(store, 1, 2)
    assert store.locate(stored) is not None
    (tmp_path / "data" / "secret.key").write_text("secret")
    (tmp_path / "outside").write_text("x")
    for path in ("secret.key", "files/../secret.key", "../outside", str(tmp_path / "outside")):
        assert store.locate(path) is None
    assert store.locate("files/1/2/missing.pdf") is None


def test_removal_is_undone_when_the_transaction_fails(store: FileStore) -> None:
    stored = put(store, 1, 2)
    with pytest.raises(ValueError, match="commit failed"), store.removal() as removal:
        removal.stage(store.batch_dir(1))
        assert store.locate(stored) is None
        raise ValueError("commit failed")
    assert store.locate(stored) is not None


def test_removal_erases_and_tolerates_missing_directories(store: FileStore) -> None:
    put(store, 1, 2)
    with store.removal() as removal:
        removal.stage(store.document_dir(1, 2))
        removal.stage(store.batch_dir(99))
    assert not store.document_dir(1, 2).exists()
    assert list(store.temp_dir.iterdir()) == []


def test_file_in_use_is_reported(store: FileStore, monkeypatch: pytest.MonkeyPatch) -> None:
    put(store, 1, 2)
    monkeypatch.setattr(file_store, "_RENAME_DELAY_SECONDS", 0)

    def locked(*_: object) -> None:
        raise PermissionError

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(ApiError) as raised, store.removal() as removal:
        removal.stage(store.batch_dir(1))
    assert raised.value.code == "INVALID_STATE_TRANSITION"


def test_recovery_after_a_crash(store: FileStore) -> None:
    kept, gone = put(store, 1, 2), put(store, 1, 3)
    for ids in ("1-2", "1-3"):
        original = store.files_dir.joinpath(*ids.split("-"))
        original.rename(store.temp_dir / f"trash-{ids}-{uuid.uuid4().hex}")
    old, recent, other = store.new_temp_path(), store.new_temp_path(), store.temp_dir / "notes.txt"
    for path in (old, recent, other):
        path.write_text("x")
    two_days_ago = time.time() - 2 * 86400
    os.utime(old, (two_days_ago, two_days_ago))

    store.recover(lambda ids: ids == [1, 2])

    assert store.locate(kept) is not None
    assert store.locate(gone) is None
    assert set(store.temp_dir.iterdir()) == {recent, other}
