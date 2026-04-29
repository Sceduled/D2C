"""Unit tests for send-window enforcement.

Uses freezegun to control time. Asia/Kolkata = UTC+5:30.
A frozen UTC time of 12:00 → IST 17:30 (inside default window 9–21).
A frozen UTC time of 22:00 → IST 03:30 next day (outside window).
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from freezegun import freeze_time

from app.send_window import is_within_window, next_window_open


# ---------------------------------------------------------------------------
# is_within_window
# ---------------------------------------------------------------------------

class TestIsWithinWindow:
    @freeze_time("2026-01-15 12:00:00", tz_offset=0)  # UTC noon → IST 17:30
    def test_default_kolkata_inside_window(self, brand):
        assert is_within_window(brand) is True

    @freeze_time("2026-01-15 22:00:00", tz_offset=0)  # UTC 22 → IST 03:30 next day
    def test_default_kolkata_outside_late_night(self, brand):
        assert is_within_window(brand) is False

    @freeze_time("2026-01-15 02:00:00", tz_offset=0)  # UTC 02 → IST 07:30 (before 9)
    def test_default_kolkata_outside_early_morning(self, brand):
        assert is_within_window(brand) is False

    @freeze_time("2026-01-15 03:30:00", tz_offset=0)  # UTC 03:30 → IST 09:00 (window opens)
    def test_kolkata_at_window_open(self, brand):
        assert is_within_window(brand) is True

    @freeze_time("2026-01-15 15:30:00", tz_offset=0)  # UTC 15:30 → IST 21:00 (window closes — exclusive)
    def test_kolkata_at_window_close_exclusive(self, brand):
        assert is_within_window(brand) is False

    def test_missing_timezone_uses_kolkata_default(self, brand):
        del brand["timezone"]
        with freeze_time("2026-01-15 12:00:00", tz_offset=0):
            assert is_within_window(brand) is True

    def test_missing_window_bounds_use_defaults(self, brand):
        del brand["send_window_start"]
        del brand["send_window_end"]
        with freeze_time("2026-01-15 12:00:00", tz_offset=0):
            assert is_within_window(brand) is True

    @freeze_time("2026-07-15 14:00:00", tz_offset=0)  # America/New_York DST
    def test_america_new_york_dst_inside(self, brand):
        brand["timezone"] = "America/New_York"
        brand["send_window_start"] = 9
        brand["send_window_end"] = 21
        # UTC 14:00 in July = NYC 10:00 EDT → inside 9-21
        assert is_within_window(brand) is True

    @freeze_time("2026-07-15 02:00:00", tz_offset=0)
    def test_america_new_york_outside(self, brand):
        brand["timezone"] = "America/New_York"
        # UTC 02:00 July = NYC 22:00 prev day → outside
        assert is_within_window(brand) is False


# ---------------------------------------------------------------------------
# next_window_open
# ---------------------------------------------------------------------------

class TestNextWindowOpen:
    @freeze_time("2026-01-15 02:00:00", tz_offset=0)  # IST 07:30 — window opens at IST 09:00 today
    def test_before_window_returns_today(self, brand):
        next_run = next_window_open(brand)
        assert next_run.tzinfo == ZoneInfo("UTC")
        # IST 9:02 = UTC 3:32
        assert next_run.hour == 3
        assert next_run.minute == 32
        assert next_run.day == 15

    @freeze_time("2026-01-15 18:00:00", tz_offset=0)  # IST 23:30 — past close, opens tomorrow
    def test_after_window_returns_tomorrow(self, brand):
        next_run = next_window_open(brand)
        # IST tomorrow 9:02 = UTC tomorrow 3:32
        assert next_run.hour == 3
        assert next_run.minute == 32
        assert next_run.day == 16

    @freeze_time("2026-01-15 12:00:00", tz_offset=0)  # IST 17:30 — inside window
    def test_inside_window_still_returns_tomorrow(self, brand):
        # The function logic: if hour < start, today; else tomorrow.
        # IST 17:30 → hour 17 >= 9 → tomorrow
        next_run = next_window_open(brand)
        assert next_run.day == 16

    @freeze_time("2026-01-15 02:00:00", tz_offset=0)
    def test_returned_datetime_is_utc(self, brand):
        nx = next_window_open(brand)
        assert nx.tzinfo == ZoneInfo("UTC")

    @freeze_time("2026-01-15 02:00:00", tz_offset=0)
    def test_custom_start_hour(self, brand):
        brand["send_window_start"] = 6
        nx = next_window_open(brand)
        # IST 06:02 = UTC 00:32
        assert nx.hour == 0
        assert nx.minute == 32
