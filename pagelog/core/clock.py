"""One source of time (seam S3). PAGELOG_NOW (ISO 8601, with zone) fixes it for tests."""
import os
from datetime import datetime, timedelta, timezone

LAGOS = timezone(timedelta(hours=1), "Africa/Lagos")  # no DST


def now() -> datetime:
    fixed = os.environ.get("PAGELOG_NOW")
    if fixed:
        t = datetime.fromisoformat(fixed.replace("Z", "+00:00"))
        if t.tzinfo is None:
            raise ValueError("PAGELOG_NOW needs a time zone")
        return t.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def stamp(t: datetime | None = None) -> str:
    return (t or now()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def lagos_day(t: datetime | None = None) -> str:
    return (t or now()).astimezone(LAGOS).strftime("%Y-%m-%d")
