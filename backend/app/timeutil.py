from datetime import UTC, datetime


def format_utc(moment: datetime) -> str:
    """The storage and API format, e.g. ``2026-01-15T08:30:00.000Z``. Sorts chronologically."""
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def utc_now() -> str:
    return format_utc(datetime.now(UTC))
