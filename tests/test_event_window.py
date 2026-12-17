"""Tests for resizing an event's window after responses exist.

An admin may extend or contract the date window and the daily hour bounds in
either direction. Availability outside the current bounds is hidden, never
deleted, so contracting and later re-expanding restores the original answers.
"""
from datetime import date, timedelta

from tests.conftest import (
    WIN_START, WIN_END, DAY_START_SLOT, DAY_END_SLOT, AVAIL_DATE, AVAIL_SLOT,
)

EARLY_DATE = (date.today() + timedelta(days=2)).isoformat()
LATE_DATE = (date.today() + timedelta(days=50)).isoformat()
EXTENDED_START = date.today().isoformat()
EXTENDED_END = (date.today() + timedelta(days=90)).isoformat()


def _body(**overrides):
    base = {
        "title": "Resizable Event",
        "description": "d",
        "timezone": "America/Chicago",
        "window_start": WIN_START,
        "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT,
        "day_end_slot": DAY_END_SLOT,
    }
    base.update(overrides)
    return base


def _resize(client, event_id, admin_token, **overrides):
    res = client.put(
        f"/api/events/{event_id}",
        json=_body(**overrides),
        headers={"X-Admin-Token": admin_token},
    )
    assert res.status_code == 200, res.text
    return res


def _result_slots(client, event_id):
    res = client.get(f"/api/events/{event_id}/results")
    assert res.status_code == 200, res.text
    return {(s["date"], s["slot"]) for s in res.json()["slots"]}


def _submit(client, event_id, name, items):
    res = client.post(
        f"/api/events/{event_id}/submissions",
        json={"name": name, "availability": items},
    )
    assert res.status_code == 201, res.text
    return res.json()


# ── extending the window ─────────────────────────────────────────────────────

def test_extend_window_end_later(client, event_id, admin_token):
    _resize(client, event_id, admin_token, window_end=EXTENDED_END)
    ev = client.get(f"/api/events/{event_id}").json()
    assert ev["window_end"] == EXTENDED_END


def test_extend_window_start_earlier(client, event_id, admin_token):
    _resize(client, event_id, admin_token, window_start=EXTENDED_START)
    ev = client.get(f"/api/events/{event_id}").json()
    assert ev["window_start"] == EXTENDED_START


def test_extend_day_hours_both_directions(client, event_id, admin_token):
    _resize(client, event_id, admin_token, day_start_slot=0, day_end_slot=48)
    ev = client.get(f"/api/events/{event_id}").json()
    assert (ev["day_start_slot"], ev["day_end_slot"]) == (0, 48)


def test_extended_window_accepts_newly_valid_submission(client, event_id, admin_token):
    # A date past the original window is rejected before the extension...
    res = client.post(f"/api/events/{event_id}/submissions", json={
        "name": "Early", "availability": [{"date": EXTENDED_END, "slot": AVAIL_SLOT, "status": "yes"}],
    })
    assert res.status_code == 422

    # ...and accepted after it
    _resize(client, event_id, admin_token, window_end=EXTENDED_END)
    _submit(client, event_id, "Later",
            [{"date": EXTENDED_END, "slot": AVAIL_SLOT, "status": "yes"}])
    assert (EXTENDED_END, AVAIL_SLOT) in _result_slots(client, event_id)


# ── contracting the window hides, never deletes ──────────────────────────────

def test_contract_dates_hides_out_of_window_availability(client, event_id, admin_token):
    _submit(client, event_id, "Alice", [
        {"date": EARLY_DATE, "slot": AVAIL_SLOT, "status": "yes"},
        {"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"},
    ])
    assert (LATE_DATE, AVAIL_SLOT) in _result_slots(client, event_id)

    _resize(client, event_id, admin_token, window_end=EARLY_DATE)
    slots = _result_slots(client, event_id)
    assert (EARLY_DATE, AVAIL_SLOT) in slots
    assert (LATE_DATE, AVAIL_SLOT) not in slots


def test_contract_hours_hides_out_of_range_slots(client, event_id, admin_token):
    _submit(client, event_id, "Alice", [
        {"date": AVAIL_DATE, "slot": DAY_START_SLOT, "status": "yes"},
        {"date": AVAIL_DATE, "slot": DAY_END_SLOT - 1, "status": "yes"},
    ])
    _resize(client, event_id, admin_token,
            day_start_slot=DAY_START_SLOT, day_end_slot=DAY_START_SLOT + 2)
    slots = _result_slots(client, event_id)
    assert (AVAIL_DATE, DAY_START_SLOT) in slots
    assert (AVAIL_DATE, DAY_END_SLOT - 1) not in slots


# ── the contract-then-expand cycle ───────────────────────────────────────────

def test_reexpanding_dates_restores_hidden_availability(client, event_id, admin_token):
    """1st window covers the answer, 2nd hides it, 3rd brings it back."""
    _submit(client, event_id, "Alice", [
        {"date": EARLY_DATE, "slot": AVAIL_SLOT, "status": "yes"},
        {"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "maybe"},
    ])
    assert (LATE_DATE, AVAIL_SLOT) in _result_slots(client, event_id)

    _resize(client, event_id, admin_token, window_end=EARLY_DATE)
    assert (LATE_DATE, AVAIL_SLOT) not in _result_slots(client, event_id)

    _resize(client, event_id, admin_token, window_end=WIN_END)
    restored = _result_slots(client, event_id)
    assert (LATE_DATE, AVAIL_SLOT) in restored
    assert (EARLY_DATE, AVAIL_SLOT) in restored


def test_reexpanding_hours_restores_hidden_slots(client, event_id, admin_token):
    _submit(client, event_id, "Alice", [
        {"date": AVAIL_DATE, "slot": DAY_START_SLOT, "status": "yes"},
        {"date": AVAIL_DATE, "slot": DAY_END_SLOT - 1, "status": "yes"},
    ])
    _resize(client, event_id, admin_token,
            day_start_slot=DAY_START_SLOT, day_end_slot=DAY_START_SLOT + 2)
    assert (AVAIL_DATE, DAY_END_SLOT - 1) not in _result_slots(client, event_id)

    _resize(client, event_id, admin_token,
            day_start_slot=DAY_START_SLOT, day_end_slot=DAY_END_SLOT)
    assert (AVAIL_DATE, DAY_END_SLOT - 1) in _result_slots(client, event_id)


def test_restored_availability_keeps_original_status(client, event_id, admin_token):
    _submit(client, event_id, "Alice",
            [{"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "maybe"}])
    _resize(client, event_id, admin_token, window_end=EARLY_DATE)
    _resize(client, event_id, admin_token, window_end=WIN_END)

    slot = next(s for s in client.get(f"/api/events/{event_id}/results").json()["slots"]
                if s["date"] == LATE_DATE)
    assert (slot["maybe"], slot["yes"]) == (1, 0)


# ── respondent's own view and edits ──────────────────────────────────────────

def test_my_submission_hides_out_of_window_answers(client, event_id, admin_token):
    sub = _submit(client, event_id, "Alice", [
        {"date": EARLY_DATE, "slot": AVAIL_SLOT, "status": "yes"},
        {"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"},
    ])
    headers = {"X-Edit-Token": sub["edit_token"]}
    _resize(client, event_id, admin_token, window_end=EARLY_DATE)

    got = client.get(f"/api/events/{event_id}/submissions/me", headers=headers).json()
    dates = {a["date"] for a in got["availability"]}
    assert dates == {EARLY_DATE}


def test_respondent_edit_during_contraction_preserves_hidden_answers(client, event_id, admin_token):
    """A respondent editing inside a narrowed window must not destroy answers
    that are merely hidden — they still return when the window re-expands."""
    sub = _submit(client, event_id, "Alice", [
        {"date": EARLY_DATE, "slot": AVAIL_SLOT, "status": "yes"},
        {"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"},
    ])
    headers = {"X-Edit-Token": sub["edit_token"]}

    _resize(client, event_id, admin_token, window_end=EARLY_DATE)

    res = client.put(f"/api/events/{event_id}/submissions", headers=headers, json={
        "availability": [{"date": EARLY_DATE, "slot": AVAIL_SLOT + 1, "status": "maybe"}],
    })
    assert res.status_code == 200, res.text

    _resize(client, event_id, admin_token, window_end=WIN_END)
    slots = _result_slots(client, event_id)
    assert (LATE_DATE, AVAIL_SLOT) in slots           # preserved through the edit
    assert (EARLY_DATE, AVAIL_SLOT + 1) in slots      # the edit landed
    assert (EARLY_DATE, AVAIL_SLOT) not in slots      # in-window answer was replaced


# ── invariants that must survive a resize ────────────────────────────────────

def test_respondent_count_unchanged_by_contraction(client, event_id, admin_token):
    _submit(client, event_id, "Alice",
            [{"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"}])
    _resize(client, event_id, admin_token, window_end=EARLY_DATE)

    res = client.get(f"/api/events/{event_id}/results").json()
    assert res["respondent_count"] == 1
    assert res["slots"] == []


def test_admin_respondent_count_unchanged_by_contraction(client, event_id, admin_token):
    _submit(client, event_id, "Alice",
            [{"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"}])
    _resize(client, event_id, admin_token, window_end=EARLY_DATE)

    res = client.get(f"/api/events/{event_id}/admin",
                     headers={"X-Admin-Token": admin_token}).json()
    assert res["respondent_count"] == 1


def test_resize_isolated_to_its_own_event(client, admin_token, event_id):
    other = client.post("/api/events", json=_body(title="Other")).json()
    _submit(client, other["event_id"], "Bob",
            [{"date": LATE_DATE, "slot": AVAIL_SLOT, "status": "yes"}])
    _resize(client, event_id, admin_token, window_end=EARLY_DATE)

    assert (LATE_DATE, AVAIL_SLOT) in _result_slots(client, other["event_id"])
