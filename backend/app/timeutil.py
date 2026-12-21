from datetime import UTC, datetime


def utc_now() -> str:
    """Current time in the storage and API format, e.g. ``2026-01-15T08:30:00.000Z``."""
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
