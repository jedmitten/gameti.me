"""Conversion between an event's local half-hour grid and UTC storage."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend.slots import (
    SLOTS_PER_DAY,
    date_range,
    event_grid,
    in_event_window,
    local_to_utc,
    utc_to_local,
)
from backend.timezones import TIMEZONES


# ── the property the whole grid depends on ───────────────────────────────────

def test_every_offered_zone_sits_on_a_30_minute_boundary():
    """A half-slot offset (e.g. Kathmandu +05:45) cannot be represented."""
    for tz in TIMEZONES:
        for probe in (datetime(2026, 1, 15, 12), datetime(2026, 7, 15, 12)):
            minutes = ZoneInfo(tz).utcoffset(probe).total_seconds() / 60
            assert minutes % 30 == 0, f"{tz} is offset {minutes} min"


# ── round trips ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tz", ["UTC", "America/Los_Angeles", "Europe/London",
                                "Asia/Tokyo", "Asia/Kolkata", "Australia/Sydney"])
@pytest.mark.parametrize("slot", [0, 1, 16, 33, 47])
def test_local_to_utc_round_trips(tz, slot):
    day = "2026-03-10"
    utc_day, utc_slot = local_to_utc(day, slot, tz)
    assert utc_to_local(utc_day, utc_slot, tz) == (day, slot)


def test_utc_is_its_own_inverse():
    assert local_to_utc("2026-05-01", 20, "UTC") == ("2026-05-01", 20)
    assert utc_to_local("2026-05-01", 20, "UTC") == ("2026-05-01", 20)


# ── known offsets ────────────────────────────────────────────────────────────

def test_los_angeles_summer_is_utc_minus_7():
    # 2026-07-15 10:00 PDT (slot 20) → 17:00 UTC (slot 34)
    assert local_to_utc("2026-07-15", 20, "America/Los_Angeles") == ("2026-07-15", 34)


def test_los_angeles_winter_is_utc_minus_8():
    # The same wall-clock hour is one slot-pair further out in January
    assert local_to_utc("2026-01-15", 20, "America/Los_Angeles") == ("2026-01-15", 36)


def test_offset_is_resolved_per_date_not_per_zone():
    """DST means a zone has no single offset — the date decides."""
    summer = local_to_utc("2026-07-15", 20, "America/Los_Angeles")
    winter = local_to_utc("2026-01-15", 20, "America/Los_Angeles")
    assert summer[1] != winter[1]


def test_half_hour_zone_shifts_by_an_odd_number_of_slots():
    # Kolkata is +05:30 — 11 slots
    assert local_to_utc("2026-06-01", 20, "Asia/Kolkata") == ("2026-06-01", 9)


# ── crossing midnight, the case that motivated all this ──────────────────────

def test_evening_in_chicago_is_the_next_day_in_utc():
    # 8pm Chicago (slot 40) on 2026-07-04 → 01:00 UTC on 2026-07-05
    assert local_to_utc("2026-07-04", 40, "America/Chicago") == ("2026-07-05", 2)


def test_evening_in_chicago_is_the_next_day_in_london():
    """The creator's 8pm lands on Bob's following calendar day."""
    utc_day, utc_slot = local_to_utc("2026-07-04", 40, "America/Chicago")
    london_day, london_slot = utc_to_local(utc_day, utc_slot, "Europe/London")
    assert london_day == "2026-07-05"
    assert london_slot == 4  # 02:00


def test_early_morning_in_tokyo_is_the_previous_day_in_utc():
    # 08:00 Tokyo (slot 16) → 23:00 UTC the day before
    assert local_to_utc("2026-06-10", 16, "Asia/Tokyo") == ("2026-06-09", 46)


# ── window membership ────────────────────────────────────────────────────────

_WIN = dict(event_tz="America/Chicago", window_start="2026-07-01",
            window_end="2026-07-31", day_start_slot=16, day_end_slot=40)


def test_slot_inside_the_window_is_kept():
    utc_day, utc_slot = local_to_utc("2026-07-04", 20, "America/Chicago")
    assert in_event_window(utc_day, utc_slot, **_WIN)


def test_slot_outside_the_daily_hours_is_filtered():
    utc_day, utc_slot = local_to_utc("2026-07-04", 44, "America/Chicago")
    assert not in_event_window(utc_day, utc_slot, **_WIN)


def test_day_end_slot_is_exclusive():
    inside = local_to_utc("2026-07-04", 39, "America/Chicago")
    outside = local_to_utc("2026-07-04", 40, "America/Chicago")
    assert in_event_window(*inside, **_WIN)
    assert not in_event_window(*outside, **_WIN)


def test_slot_outside_the_date_window_is_filtered():
    utc_day, utc_slot = local_to_utc("2026-08-05", 20, "America/Chicago")
    assert not in_event_window(utc_day, utc_slot, **_WIN)


def test_window_membership_survives_a_utc_date_rollover():
    """A late event-local slot stored on the next UTC date is still in-window."""
    utc_day, utc_slot = local_to_utc("2026-07-04", 39, "America/Chicago")
    assert utc_day == "2026-07-05"      # stored a day later in UTC
    assert in_event_window(utc_day, utc_slot, **_WIN)


# ── grid helpers ─────────────────────────────────────────────────────────────

def test_date_range_is_inclusive():
    assert date_range("2026-07-01", "2026-07-03") == ["2026-07-01", "2026-07-02", "2026-07-03"]


def test_date_range_single_day():
    assert date_range("2026-07-01", "2026-07-01") == ["2026-07-01"]


def test_event_grid_covers_every_selectable_cell():
    grid = event_grid("2026-07-01", "2026-07-02", 16, 20)
    assert grid == [
        ("2026-07-01", 16), ("2026-07-01", 17), ("2026-07-01", 18), ("2026-07-01", 19),
        ("2026-07-02", 16), ("2026-07-02", 17), ("2026-07-02", 18), ("2026-07-02", 19),
    ]


def test_slots_per_day_is_48():
    assert SLOTS_PER_DAY == 48
