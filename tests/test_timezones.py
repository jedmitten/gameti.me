"""Timezones are drawn from one static list, shared by the picker and the validator.
"""
from zoneinfo import ZoneInfo

import pytest

from backend.timezones import TIMEZONES, is_valid_timezone
from tests.conftest import WIN_START, WIN_END, DAY_START_SLOT, DAY_END_SLOT


def _body(tz):
    return {
        "title": "TZ Event",
        "timezone": tz,
        "window_start": WIN_START,
        "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT,
        "day_end_slot": DAY_END_SLOT,
    }


# ── the list itself ──────────────────────────────────────────────────────────

def test_every_entry_is_a_real_iana_zone():
    for tz in TIMEZONES:
        ZoneInfo(tz)  # raises if the zone does not exist


def test_list_has_no_duplicates():
    assert len(TIMEZONES) == len(set(TIMEZONES))


def test_utc_is_offered():
    assert "UTC" in TIMEZONES


# ── the endpoint that feeds the picker ───────────────────────────────────────

def test_timezones_endpoint_returns_the_list(client):
    res = client.get("/api/timezones")
    assert res.status_code == 200
    assert res.json()["timezones"] == list(TIMEZONES)


def test_timezones_endpoint_needs_no_auth(client):
    assert client.get("/api/timezones").status_code == 200


# ── validation on create ─────────────────────────────────────────────────────

@pytest.mark.parametrize("tz", ["UTC", "America/Chicago", "Europe/London", "Asia/Tokyo"])
def test_listed_timezone_accepted(client, tz):
    assert client.post("/api/events", json=_body(tz)).status_code == 201


@pytest.mark.parametrize("tz", [
    "Not/A/Real/Zone",
    "",
    "<script>alert(1)</script>",
    "utc",              # case-sensitive: IANA names are exact
    "America/chicago",
    "EST5EDT",          # a real tzdata name, deliberately not offered
    "x" * 200,
])
def test_unlisted_timezone_rejected(client, tz):
    assert client.post("/api/events", json=_body(tz)).status_code == 422


def test_rejection_does_not_create_the_event(client):
    before = client.post("/api/events", json=_body("Not/A/Real/Zone"))
    assert before.status_code == 422
    assert "event_id" not in before.json()


# ── validation on update, inherited from the create model ────────────────────

def test_update_rejects_unlisted_timezone(client, event_id, admin_token):
    res = client.put(f"/api/events/{event_id}", json=_body("Not/A/Real/Zone"),
                     headers={"X-Admin-Token": admin_token})
    assert res.status_code == 422


def test_update_accepts_listed_timezone(client, event_id, admin_token):
    res = client.put(f"/api/events/{event_id}", json=_body("Europe/Paris"),
                     headers={"X-Admin-Token": admin_token})
    assert res.status_code == 200
    assert client.get(f"/api/events/{event_id}").json()["timezone"] == "Europe/Paris"


# ── the helper ───────────────────────────────────────────────────────────────

def test_is_valid_timezone_matches_the_list():
    assert is_valid_timezone("UTC")
    assert not is_valid_timezone("Not/A/Real/Zone")
    assert not is_valid_timezone("")


# ── the picker must not drift from the list ──────────────────────────────────

def test_picker_offers_only_supported_zones(client):
    """Every <option> on the create page must be a zone the API will accept.

    Guards the failure this list was introduced to fix: the picker previously
    offered "America/Honolulu", which is not an IANA zone at all.
    """
    import re
    from pathlib import Path

    html = Path(__file__).parent.parent.joinpath("frontend/index.html").read_text()
    offered = [v for v in re.findall(r'<option value="([^"]+)"', html) if "/" in v or v == "UTC"]
    assert offered, "no timezone options found on the create page"
    unsupported = [v for v in offered if not is_valid_timezone(v)]
    assert unsupported == [], f"picker offers zones the API rejects: {unsupported}"
