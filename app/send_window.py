"""
Send-window enforcement.

Prevents messages from being sent outside brand-configured hours.
Defaults: Asia/Kolkata timezone, 09:00–21:00.
Uses Python stdlib zoneinfo (no extra dependency, requires Python 3.9+).
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def is_within_window(brand: dict) -> bool:
    """True if current local time is inside the brand's send window."""
    tz = ZoneInfo(brand.get("timezone", "Asia/Kolkata"))
    start = int(brand.get("send_window_start", 9))
    end   = int(brand.get("send_window_end", 21))
    now   = datetime.now(tz)
    return start <= now.hour < end


def next_window_open(brand: dict) -> datetime:
    """
    Returns the next UTC datetime when the send window opens.
    Used by the scheduler to reschedule a job that fired outside the window.
    """
    tz    = ZoneInfo(brand.get("timezone", "Asia/Kolkata"))
    start = int(brand.get("send_window_start", 9))
    now   = datetime.now(tz)

    if now.hour < start:
        # window opens later today
        candidate = now.replace(hour=start, minute=2, second=0, microsecond=0)
    else:
        # window opens tomorrow
        candidate = (now + timedelta(days=1)).replace(
            hour=start, minute=2, second=0, microsecond=0
        )

    return candidate.astimezone(ZoneInfo("UTC"))
