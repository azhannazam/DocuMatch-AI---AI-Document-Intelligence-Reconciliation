import os
import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.security import LoginLimiter, Passwords, Sessions, load_or_create_secret


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_passwords_are_argon2id_and_verify() -> None:
    passwords = Passwords()
    hashed = passwords.hash("a long password")
    assert hashed.startswith("$argon2id$")
    assert passwords.verify(hashed, "a long password")
    assert not passwords.verify(hashed, "A long password")
    assert not passwords.verify(None, "a long password")
    assert not passwords.verify("not a hash", "a long password")


def test_unknown_user_costs_the_same_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    passwords = Passwords()
    calls = []
    verify = passwords._hasher.verify

    class Spy:
        def verify(self, hashed: str, password: str) -> bool:
            calls.append(hashed)
            return verify(hashed, password)

    monkeypatch.setattr(passwords, "_hasher", Spy())
    passwords.verify(None, "guess")
    assert len(calls) == 1
    assert calls[0].startswith("$argon2id$")


def test_session_round_trip_and_idle_expiry() -> None:
    clock = Clock()
    sessions = Sessions("secret", 3600, clock)
    value = sessions.issue(7, "hash")
    token = sessions.read(value)
    assert token is not None
    assert token.user_id == 7
    assert sessions.matches(token, "hash")
    assert not sessions.matches(token, "changed hash")
    assert not sessions.needs_renewal(token)
    clock.now += 600
    assert sessions.needs_renewal(token)
    clock.now += 3000
    assert sessions.read(value) is not None
    clock.now += 1
    assert sessions.read(value) is None


@pytest.mark.parametrize("value", ["", "garbage", "a.b", "WzFd.x", "\u00e9"])
def test_session_rejects_malformed_tokens(value: str) -> None:
    assert Sessions("secret", 3600).read(value) is None


def test_session_rejects_other_secret_and_wrong_shape() -> None:
    sessions = Sessions("secret", 3600)
    assert sessions.read(Sessions("other", 3600).issue(1, "hash")) is None
    assert sessions.read(str(sessions._serializer.dumps([1]))) is None


def test_limiter_locks_after_five_failures_and_recovers() -> None:
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for name in ("Ann", "ann", "ANN", "aNN", "ann"):
        assert limiter.begin_attempt(name) == 0
    assert limiter.begin_attempt("ann") == 900
    assert limiter.begin_attempt("bob") == 0
    clock.now += 899.5
    assert limiter.begin_attempt("ann") == 1
    clock.now += 0.5
    assert limiter.begin_attempt("ann") == 0


def test_limiter_success_clears_the_count() -> None:
    limiter = LoginLimiter()
    for _ in range(20):
        assert limiter.begin_attempt("ann") == 0
        limiter.succeeded("ANN")


def test_limiter_counts_parallel_attempts() -> None:
    limiter = LoginLimiter()
    with ThreadPoolExecutor(16) as pool:
        allowed = [wait == 0 for wait in pool.map(limiter.begin_attempt, ["ann"] * 100)]
    assert sum(allowed) == 5


def test_limiter_memory_is_bounded_without_releasing_locked_accounts() -> None:
    limiter = LoginLimiter(max_usernames=50)
    for _ in range(5):
        limiter.begin_attempt("ann")
    for number in range(500):
        limiter.begin_attempt(f"flood{number}")
    assert len(limiter._attempts) == 50
    assert limiter.begin_attempt("ann") > 0


def test_limiter_evicts_the_oldest_when_all_are_locked() -> None:
    limiter = LoginLimiter(max_failures=1, max_usernames=2)
    for name in ("a", "b", "c"):
        limiter.begin_attempt(name)
    assert list(limiter._attempts) == ["b", "c"]


def test_secret_is_generated_once(tmp_path: Path) -> None:
    path = tmp_path / "secret.key"
    secret = load_or_create_secret(path)
    assert len(secret) >= 32
    assert load_or_create_secret(path) == secret
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.skipif(sys.platform != "win32", reason="Windows access lists")
def test_secret_access_list_names_only_the_owner(tmp_path: Path) -> None:
    import subprocess

    path = tmp_path / "secret.key"
    load_or_create_secret(path)
    output = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True)
    grants = [part for part in output.stdout.split() if ":(" in part]
    assert len(grants) == 1
    assert os.environ["USERNAME"].casefold() in output.stdout.casefold()


def test_empty_secret_file_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "secret.key"
    path.touch()
    with pytest.raises(RuntimeError, match="empty"):
        load_or_create_secret(path)
