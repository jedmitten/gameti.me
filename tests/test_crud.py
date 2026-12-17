"""Tests for the fuller CRUD surface: event update/restore/copy,
submission deletion, and account update/deletion."""
from datetime import date, timedelta

from tests.conftest import (
    WIN_START, WIN_END, DAY_START_SLOT, DAY_END_SLOT, AVAIL_DATE, AVAIL_SLOT,
)


def _body(**overrides):
    base = {
        "title": "Editable Event",
        "description": "before",
        "timezone": "America/Chicago",
        "window_start": WIN_START,
        "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT,
        "day_end_slot": DAY_END_SLOT,
    }
    base.update(overrides)
    return base


# ── event update ──────────────────────────────────────────────────────────────

def test_update_event_changes_fields(client, event_id, admin_token):
    res = client.put(
        f"/api/events/{event_id}",
        json=_body(title="Renamed", description="after"),
        headers={"X-Admin-Token": admin_token},
    )
    assert res.status_code == 200
    got = client.get(f"/api/events/{event_id}").json()
    assert got["title"] == "Renamed"
    assert got["description"] == "after"


def test_update_event_wrong_token(client, event_id):
    res = client.put(
        f"/api/events/{event_id}",
        json=_body(),
        headers={"X-Admin-Token": "nope"},
    )
    assert res.status_code == 403


def test_update_event_not_found(client):
    res = client.put(
        "/api/events/does-not-exist",
        json=_body(),
        headers={"X-Admin-Token": "any"},
    )
    assert res.status_code == 404


def test_update_event_invalid_slots_rejected(client, event_id, admin_token):
    res = client.put(
        f"/api/events/{event_id}",
        json=_body(day_start_slot=30, day_end_slot=20),
        headers={"X-Admin-Token": admin_token},
    )
    assert res.status_code == 422


def test_update_event_hides_out_of_range_availability(client, event_id, admin_token):
    # Respondent marks two slots; one will fall outside the tightened bounds.
    # The out-of-range answer is hidden from results, not deleted — see
    # tests/test_event_window.py for the contract-then-expand behaviour.
    client.post(f"/api/events/{event_id}/submissions", json={
        "name": "Alice",
        "availability": [
            {"date": AVAIL_DATE, "slot": DAY_START_SLOT, "status": "yes"},
            {"date": AVAIL_DATE, "slot": DAY_END_SLOT - 1, "status": "yes"},
        ],
    })

    # Tighten the daily window so the late slot is now out of range
    client.put(
        f"/api/events/{event_id}",
        json=_body(day_start_slot=DAY_START_SLOT, day_end_slot=DAY_START_SLOT + 2),
        headers={"X-Admin-Token": admin_token},
    )

    slots = client.get(f"/api/events/{event_id}/results").json()["slots"]
    remaining = {(s["date"], s["slot"]) for s in slots}
    assert (AVAIL_DATE, DAY_START_SLOT) in remaining
    assert (AVAIL_DATE, DAY_END_SLOT - 1) not in remaining


def test_update_deleted_event_rejected(client, event_id, admin_token):
    client.delete(f"/api/events/{event_id}", headers={"X-Admin-Token": admin_token})
    res = client.put(
        f"/api/events/{event_id}",
        json=_body(title="x"),
        headers={"X-Admin-Token": admin_token},
    )
    assert res.status_code == 410


# ── restore ───────────────────────────────────────────────────────────────────

def test_restore_non_deleted_event_conflict(client, event_id, admin_token):
    res = client.post(f"/api/events/{event_id}/restore", headers={"X-Admin-Token": admin_token})
    assert res.status_code == 409


def test_restore_wrong_token(client, event_id, admin_token):
    client.delete(f"/api/events/{event_id}", headers={"X-Admin-Token": admin_token})
    res = client.post(f"/api/events/{event_id}/restore", headers={"X-Admin-Token": "nope"})
    assert res.status_code == 403


# ── copy ──────────────────────────────────────────────────────────────────────

def test_copy_event_creates_independent_event(client, event_id, admin_token):
    res = client.post(f"/api/events/{event_id}/copy", headers={"X-Admin-Token": admin_token})
    assert res.status_code == 201
    data = res.json()
    assert data["event_id"] != event_id
    assert data["admin_token"] != admin_token

    # Copy carries the same settings but no responses
    src = client.get(f"/api/events/{event_id}").json()
    copy = client.get(f"/api/events/{data['event_id']}").json()
    assert copy["title"] == src["title"]
    assert copy["window_start"] == src["window_start"]
    assert copy["day_start_slot"] == src["day_start_slot"]
    assert client.get(f"/api/events/{data['event_id']}/results").json()["respondent_count"] == 0


def test_copy_event_does_not_carry_submissions(client, event_id, admin_token, avail_items):
    client.post(f"/api/events/{event_id}/submissions", json={
        "name": "Alice", "availability": avail_items,
    })
    copy = client.post(f"/api/events/{event_id}/copy", headers={"X-Admin-Token": admin_token}).json()
    results = client.get(f"/api/events/{copy['event_id']}/results").json()
    assert results["respondent_count"] == 0


def test_copy_event_wrong_token(client, event_id):
    res = client.post(f"/api/events/{event_id}/copy", headers={"X-Admin-Token": "nope"})
    assert res.status_code == 403


def test_copy_new_admin_token_controls_copy_only(client, event_id, admin_token):
    copy = client.post(f"/api/events/{event_id}/copy", headers={"X-Admin-Token": admin_token}).json()
    # Original admin token must not manage the copy
    res = client.delete(f"/api/events/{copy['event_id']}", headers={"X-Admin-Token": admin_token})
    assert res.status_code == 403
    # The copy's own token works
    res2 = client.delete(f"/api/events/{copy['event_id']}", headers={"X-Admin-Token": copy["admin_token"]})
    assert res2.status_code == 204


# ── submission delete ─────────────────────────────────────────────────────────

def test_delete_submission_with_edit_token(client, event_id, avail_items):
    sub = client.post(f"/api/events/{event_id}/submissions", json={
        "name": "Alice", "availability": avail_items,
    }).json()

    res = client.delete(
        f"/api/events/{event_id}/submissions",
        headers={"X-Edit-Token": sub["edit_token"]},
    )
    assert res.status_code == 204
    # Respondent count drops back to zero
    assert client.get(f"/api/events/{event_id}/results").json()["respondent_count"] == 0
    # Token no longer resolves a submission
    me = client.get(
        f"/api/events/{event_id}/submissions/me",
        headers={"X-Edit-Token": sub["edit_token"]},
    )
    assert me.status_code == 401


def test_delete_submission_with_session_token(client, event_id, session_token, avail_items):
    client.post(
        f"/api/events/{event_id}/submissions",
        json={"name": "testuser", "availability": avail_items},
        headers={"X-Session-Token": session_token},
    )
    res = client.delete(
        f"/api/events/{event_id}/submissions",
        headers={"X-Session-Token": session_token},
    )
    assert res.status_code == 204
    assert client.get(f"/api/events/{event_id}/results").json()["respondent_count"] == 0


def test_delete_submission_no_auth(client, event_id):
    res = client.delete(f"/api/events/{event_id}/submissions")
    assert res.status_code == 401


def test_delete_submission_bad_edit_token(client, event_id):
    res = client.delete(
        f"/api/events/{event_id}/submissions",
        headers={"X-Edit-Token": "bad"},
    )
    assert res.status_code == 401


# ── account update ────────────────────────────────────────────────────────────

def test_update_account_email(client, session_token):
    res = client.patch(
        "/api/accounts/me",
        json={"email": "new@example.com"},
        headers={"X-Session-Token": session_token},
    )
    assert res.status_code == 200
    assert res.json()["has_email"] is True


def test_update_account_passphrase_allows_new_login(client, account):
    session = account["session_token"]
    res = client.patch(
        "/api/accounts/me",
        json={"passphrase": "brandnewpass123"},
        headers={"X-Session-Token": session},
    )
    assert res.status_code == 200
    login = client.post("/api/accounts/session", json={
        "username": "testuser", "passphrase": "brandnewpass123",
    })
    assert login.status_code == 200


def test_update_account_passphrase_revokes_other_sessions(client, account):
    first = account["session_token"]
    # Open a second session
    second = client.post("/api/accounts/session", json={
        "username": "testuser", "passphrase": "securepassword123",
    }).json()["session_token"]

    # Change passphrase using the first session
    client.patch(
        "/api/accounts/me",
        json={"passphrase": "yetanotherpass1"},
        headers={"X-Session-Token": first},
    )

    # First session still valid, second is revoked
    assert client.get("/api/accounts/me", headers={"X-Session-Token": first}).status_code == 200
    assert client.get("/api/accounts/me", headers={"X-Session-Token": second}).status_code == 401


def test_update_account_weak_passphrase_rejected(client, session_token):
    res = client.patch(
        "/api/accounts/me",
        json={"passphrase": "short"},
        headers={"X-Session-Token": session_token},
    )
    assert res.status_code == 422


def test_update_account_no_fields_rejected(client, session_token):
    res = client.patch(
        "/api/accounts/me",
        json={},
        headers={"X-Session-Token": session_token},
    )
    assert res.status_code == 422


def test_update_account_no_auth(client):
    res = client.patch("/api/accounts/me", json={"email": "x@y.com"})
    assert res.status_code == 422  # missing required header


# ── account delete ────────────────────────────────────────────────────────────

def test_delete_account_removes_login(client, account):
    session = account["session_token"]
    res = client.delete("/api/accounts/me", headers={"X-Session-Token": session})
    assert res.status_code == 204
    # Session is gone; username is free again
    assert client.get("/api/accounts/me", headers={"X-Session-Token": session}).status_code == 401
    chk = client.post("/api/accounts/check-username", json={"username": "testuser"})
    assert chk.json()["available"] is True


def test_delete_account_detaches_submissions(client, event_id, account):
    session = account["session_token"]
    client.post(
        f"/api/events/{event_id}/submissions",
        json={"name": "testuser", "availability": [
            {"date": AVAIL_DATE, "slot": AVAIL_SLOT, "status": "yes"},
        ]},
        headers={"X-Session-Token": session},
    )
    client.delete("/api/accounts/me", headers={"X-Session-Token": session})
    # The response itself survives (account_id set to NULL), still counted
    assert client.get(f"/api/events/{event_id}/results").json()["respondent_count"] == 1


def test_delete_account_no_auth(client):
    res = client.delete("/api/accounts/me")
    assert res.status_code == 422  # missing required header
