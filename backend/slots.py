"""Conversion between an event's local half-hour grid and UTC.

The database stores availability as UTC (`avail_date`, `slot`). Everything the
user sees or submits is expressed in some *local* frame — the event's timezone
for the grid itself, the viewer's timezone for the labels on it. This module is
the only place those frames meet.

A slot is a half-hour index from local midnight: 0 = 00:00, 1 = 00:30 … 47 = 23:30.
Converting between zones is always a whole number of slots because every zone in
`backend.timezones` sits on a 30-minute boundary — deliberately, since zones like
Asia/Kathmandu (+05:45) and Pacific/Chatham (+12:45) do not and cannot be
represented on this grid. `tests/test_slots.py` enforces that property.

Offsets are resolved per date, not per zone: 36 of the 64 offered zones observe
daylight saving, so America/Los_Angeles is UTC-8 in January and UTC-7 in July.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SLOTS_PER_DAY = 48
_MINUTES_PER_SLOT = 30


def _to_datetime(day: str, slot: int, tz: str) -> datetime:
    """A local (date, slot) pair as an aware datetime in `tz`."""
    y, m, d = (int(part) for part in day.split("-"))
    return datetime(
        y, m, d,
        hour=slot // 2,
        minute=(slot % 2) * _MINUTES_PER_SLOT,
        tzinfo=ZoneInfo(tz),
    )


def _from_datetime(moment: datetime) -> tuple[str, int]:
    """An aware datetime back to a (date, slot) pair in its own zone."""
    return (
        moment.date().isoformat(),
        moment.hour * 2 + (1 if moment.minute >= _MINUTES_PER_SLOT else 0),
    )


def local_to_utc(day: str, slot: int, tz: str) -> tuple[str, int]:
    """A (date, slot) in `tz` to the equivalent (date, slot) in UTC."""
    return _from_datetime(_to_datetime(day, slot, tz).astimezone(timezone.utc))


def utc_to_local(day: str, slot: int, tz: str) -> tuple[str, int]:
    """A (date, slot) in UTC to the equivalent (date, slot) in `tz`."""
    return _from_datetime(_to_datetime(day, slot, "UTC").astimezone(ZoneInfo(tz)))


def event_local(utc_day: str, utc_slot: int, event) -> tuple[str, int] | None:
    """A stored UTC slot as the event's own local (date, slot), or None when it
    falls outside the event's current bounds.

    Availability is never deleted when an admin contracts a window: it is
    filtered here at read time, so re-expanding the window restores it. The
    check happens after converting back to the event's zone, because the UTC
    value of a given local hour shifts with daylight saving.
    """
    day, slot = utc_to_local(utc_day, utc_slot, event["timezone"])
    if event["window_start"] <= day <= event["window_end"] and \
            event["day_start_slot"] <= slot < event["day_end_slot"]:
        return day, slot
    return None
