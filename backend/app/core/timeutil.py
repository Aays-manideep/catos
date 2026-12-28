from datetime import datetime, timezone


def utcnow() -> str:
    """Timestamps are stored as ISO text in UTC, e.g. 2026-12-04T06:10:00+00:00."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
