"""One place for "what time is it" so the app behaves the same on any server.

Hosting providers usually run in UTC while the parking lot (and its users) are in
India. All timestamps are stored as naive ISO strings in the app's time zone.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from backend.config import Config

_TZ = ZoneInfo(Config.TIMEZONE)


def now() -> datetime:
    """Current wall-clock time in the app time zone, without tzinfo."""
    return datetime.now(_TZ).replace(tzinfo=None)


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def parse(value) -> datetime | None:
    """Parse an ISO timestamp produced by this app (or a browser datetime-local)."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(_TZ).replace(tzinfo=None)
    return dt
