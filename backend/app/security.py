"""Password hashing, session tokens, the login limiter and the session secret."""

import hashlib
import hmac
import logging
import os
import secrets
import subprocess
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from math import ceil
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from itsdangerous import BadSignature, URLSafeSerializer

logger = logging.getLogger(__name__)

# Each Argon2 computation uses 64 MiB, so unlimited parallel logins could exhaust memory.
_MAX_PARALLEL_HASHES = 4


class Passwords:
    def __init__(self) -> None:
        self._hasher = PasswordHasher()
        self._slots = threading.BoundedSemaphore(_MAX_PARALLEL_HASHES)
        self._decoy_hash = self._hasher.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        with self._slots:
            return self._hasher.hash(password)

    def verify(self, password_hash: str | None, password: str) -> bool:
        """Check a password. Pass ``None`` for an unknown user: the same work is done, so the
        response time does not reveal which usernames exist.
        """
        with self._slots:
            try:
                self._hasher.verify(password_hash or self._decoy_hash, password)
            except (VerificationError, InvalidHashError):
                return False
        return password_hash is not None


@dataclass(frozen=True, slots=True)
class SessionToken:
    user_id: int
    password_fingerprint: str
    issued_at: float


class Sessions:
    """Signed, stateless session tokens with a sliding idle timeout (technical design, D6)."""

    # Renewing on every request would let a response that was already in flight during logout
    # restore the cookie. Renewing only older tokens makes that very unlikely.
    _RENEW_AFTER_SECONDS = 300.0

    def __init__(
        self, secret: str, idle_seconds: float, clock: Callable[[], float] = time.time
    ) -> None:
        self._secret = secret.encode()
        self._serializer = URLSafeSerializer(
            self._secret,
            salt="dm_session",
            signer_kwargs={"key_derivation": "hmac", "digest_method": hashlib.sha256},
        )
        self.idle_seconds = idle_seconds
        self.clock = clock

    def _fingerprint(self, password_hash: str) -> str:
        return hmac.new(self._secret, password_hash.encode(), hashlib.sha256).hexdigest()[:32]

    def issue(self, user_id: int, password_hash: str) -> str:
        return str(
            self._serializer.dumps([user_id, self._fingerprint(password_hash), self.clock()])
        )

    def read(self, value: str) -> SessionToken | None:
        """The token's content, or ``None`` when it is forged, malformed or expired."""
        try:
            token = SessionToken(*self._serializer.loads(value))
        except (BadSignature, TypeError):
            return None
        return token if self._age(token) <= self.idle_seconds else None

    def matches(self, token: SessionToken, password_hash: str) -> bool:
        """False when the password has changed since the token was issued."""
        return hmac.compare_digest(token.password_fingerprint, self._fingerprint(password_hash))

    def needs_renewal(self, token: SessionToken) -> bool:
        return self._age(token) >= min(self._RENEW_AFTER_SECONDS, self.idle_seconds / 10)

    def _age(self, token: SessionToken) -> float:
        return self.clock() - token.issued_at


class LoginLimiter:
    """At most ``max_failures`` failed logins per username in any window (design, D7)."""

    def __init__(
        self,
        max_failures: int = 5,
        window_seconds: float = 15 * 60,
        max_usernames: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_failures = max_failures
        self._window = window_seconds
        self._max_usernames = max_usernames
        self.clock = clock
        self._attempts: OrderedDict[str, deque[float]] = OrderedDict()
        self._lock = threading.Lock()

    def begin_attempt(self, username: str) -> int:
        """Return 0 and count the attempt, or the seconds to wait when locked out.

        The attempt counts as failed until ``succeeded`` is called. Counting afterwards would
        let many parallel guesses pass before the first failure was recorded.
        """
        key = username.casefold()
        now = self.clock()
        with self._lock:
            attempts = self._attempts.setdefault(key, deque())
            self._attempts.move_to_end(key)
            while attempts and attempts[0] <= now - self._window:
                attempts.popleft()
            if len(attempts) >= self._max_failures:
                return max(1, ceil(attempts[0] + self._window - now))
            attempts.append(now)
            if len(self._attempts) > self._max_usernames:
                self._evict(now)
            return 0

    def succeeded(self, username: str) -> None:
        with self._lock:
            self._attempts.pop(username.casefold(), None)

    def _evict(self, now: float) -> None:
        # Prefer entries that no longer matter, then ones that are not locked out, so that
        # flooding with random names does not release a locked account.
        def removable(attempts: deque[float]) -> bool:
            return attempts[-1] <= now - self._window or len(attempts) < self._max_failures

        victim = next(
            (key for key, attempts in self._attempts.items() if removable(attempts)),
            next(iter(self._attempts)),
        )
        del self._attempts[victim]


def load_or_create_secret(path: Path) -> str:
    """Read the session secret, generating it on first run."""
    with suppress(FileExistsError):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as file:
            file.write(secrets.token_urlsafe(48))
        _restrict_to_owner_on_windows(path)
    secret = path.read_text(encoding="ascii").strip()
    if not secret:
        raise RuntimeError(f"{path} is empty. Delete it to generate a new session secret.")
    return secret


def _restrict_to_owner_on_windows(path: Path) -> None:
    """Windows ignores the mode given to ``os.open``, so set an access list instead."""
    # os.name, not sys.platform: mypy treats code behind the latter as unreachable on Linux.
    if os.name != "nt":
        return
    system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
    icacls = str(Path(system_root) / "System32" / "icacls.exe")
    owner = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ.get('USERNAME', '')}"
    try:
        # Grant first: if the account cannot be resolved, inherited access is still in place.
        for arguments in (["/grant:r", f"{owner}:F"], ["/inheritance:r"]):
            subprocess.run([icacls, str(path), *arguments], check=True, capture_output=True)  # noqa: S603
    except (OSError, subprocess.CalledProcessError):
        logger.warning("session_secret_permissions_not_restricted")
