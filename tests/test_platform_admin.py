"""Tests for the platform admin (moderation) capability."""
import pytest

from backend.config import settings
from tests.conftest import WIN_START, WIN_END, DAY_START_SLOT, DAY_END_SLOT


@pytest.fixture
def admin_session(client):
    """Register the configured platform-admin username → promoted on register."""
    prev = settings.platform_admin_username
    settings.platform_admin_username = "bossadmin"
    res = client.post("/api/accounts", json={
        "username": "bossadmin", "email": "boss@example.com", "passphrase": "adminpass123",
    })
    assert res.status_code == 201
    yield res.json()["session_token"]
    settings.platform_admin_username = prev


def _mk_user(client, username, passphrase="userpass123"):
    res = client.post("/api/accounts", json={
        "username": username, "email": f"{username}@example.com", "passphrase": passphrase,
    })
    assert res.status_code == 201
    return res.json()


# ── promotion / role ──────────────────────────────────────────────────────────

def test_admin_account_is_flagged(client, admin_session):
    me = client.get("/api/accounts/me", headers={"X-Session-Token": admin_session}).json()
    assert me["is_admin"] is True


def test_regular_account_not_admin(client, account):
    me = client.get("/api/accounts/me", headers={"X-Session-Token": account["session_token"]}).json()
    assert me["is_admin"] is False


def test_login_promotes_existing_account(client):
    prev = settings.platform_admin_username
    settings.platform_admin_username = ""
    try:
        # Registered before being configured as admin → not admin yet
        acct = _mk_user(client, "latebloomer")
        me = client.get("/api/accounts/me", headers={"X-Session-Token": acct["session_token"]}).json()
        assert me["is_admin"] is False

        # Configure + log in → promoted
        settings.platform_admin_username = "latebloomer"
        login = client.post("/api/accounts/session", json={
            "username": "latebloomer", "passphrase": "userpass123",
        }).json()
        me2 = client.get("/api/accounts/me", headers={"X-Session-Token": login["session_token"]}).json()
        assert me2["is_admin"] is True
    finally:
        settings.platform_admin_username = prev


# ── status ────────────────────────────────────────────────────────────────────

def test_status_admin(client, admin_session):
    res = client.get("/api/platform-admin/status", headers={"X-Session-Token": admin_session})
    assert res.status_code == 200
    assert res.json()["is_admin"] is True


def test_status_non_admin(client, account):
    res = client.get("/api/platform-admin/status", headers={"X-Session-Token": account["session_token"]})
    assert res.json()["is_admin"] is False


def test_status_no_token(client):
    res = client.get("/api/platform-admin/status")
    assert res.json()["is_admin"] is False


# ── authorization ─────────────────────────────────────────────────────────────

def test_events_requires_admin(client, account):
    res = client.get("/api/platform-admin/events", headers={"X-Session-Token": account["session_token"]})
    assert res.status_code == 403


def test_events_requires_session(client):
    res = client.get("/api/platform-admin/events")
    assert res.status_code == 401


# ── events moderation ─────────────────────────────────────────────────────────

def test_list_events_exposes_content_for_moderation(client, admin_session, event):
    """Titles and descriptions are decrypted so content can be moderated."""
    data = client.get("/api/platform-admin/events", headers={"X-Session-Token": admin_session}).json()
    ids = [e["id"] for e in data["events"]]
    assert event["event_id"] in ids
    ev = next(e for e in data["events"] if e["id"] == event["event_id"])
    assert ev["title"] == "Test Event"
    assert ev["description"] == "A test event"
    assert ev["respondent_count"] == 0
    assert "deleted" in ev and "window_start" in ev


def test_list_events_handles_missing_description(client, admin_session):
    """description_enc is nullable — it must come back as None, not raise."""
    res = client.post("/api/events", json={
        "title": "No Description", "timezone": "UTC",
        "window_start": WIN_START, "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT, "day_end_slot": DAY_END_SLOT,
    })
    assert res.status_code == 201
    data = client.get("/api/platform-admin/events", headers={"X-Session-Token": admin_session}).json()
    ev = next(e for e in data["events"] if e["id"] == res.json()["event_id"])
    assert ev["title"] == "No Description"
    assert ev["description"] is None


def test_list_events_never_exposes_individual_responses(client, admin_session, event, avail_items):
    """Content is visible; who answered what is still not."""
    client.post(f"/api/events/{event['event_id']}/submissions",
                json={"name": "Alice", "availability": avail_items})
    data = client.get("/api/platform-admin/events", headers={"X-Session-Token": admin_session}).json()
    ev = next(e for e in data["events"] if e["id"] == event["event_id"])
    assert ev["respondent_count"] == 1
    assert "Alice" not in str(data)
    for leaked in ("availability", "submissions", "name", "names", "responses"):
        assert leaked not in ev


def test_admin_delete_and_restore_event(client, admin_session, event):
    eid = event["event_id"]
    d = client.post(f"/api/platform-admin/events/{eid}/delete", headers={"X-Session-Token": admin_session})
    assert d.status_code == 200
    assert client.get(f"/api/events/{eid}").status_code == 410  # hidden from public

    r = client.post(f"/api/platform-admin/events/{eid}/restore", headers={"X-Session-Token": admin_session})
    assert r.status_code == 200
    assert client.get(f"/api/events/{eid}").status_code == 200


def test_delete_event_not_found(client, admin_session):
    res = client.post("/api/platform-admin/events/nope/delete", headers={"X-Session-Token": admin_session})
    assert res.status_code == 404


def test_delete_event_requires_admin(client, account, event):
    res = client.post(
        f"/api/platform-admin/events/{event['event_id']}/delete",
        headers={"X-Session-Token": account["session_token"]},
    )
    assert res.status_code == 403


# ── user moderation ───────────────────────────────────────────────────────────

def test_admin_reset_passphrase(client, admin_session):
    _mk_user(client, "victim", "originalpass1")
    res = client.post(
        "/api/platform-admin/users/reset-passphrase",
        json={"username": "victim", "new_passphrase": "resetpass9999"},
        headers={"X-Session-Token": admin_session},
    )
    assert res.status_code == 200
    # New passphrase works; old one does not
    assert client.post("/api/accounts/session", json={"username": "victim", "passphrase": "resetpass9999"}).status_code == 200
    assert client.post("/api/accounts/session", json={"username": "victim", "passphrase": "originalpass1"}).status_code == 401


def test_admin_reset_passphrase_revokes_sessions(client, admin_session):
    victim = _mk_user(client, "victim2", "originalpass1")
    client.post(
        "/api/platform-admin/users/reset-passphrase",
        json={"username": "victim2", "new_passphrase": "resetpass9999"},
        headers={"X-Session-Token": admin_session},
    )
    assert client.get("/api/accounts/me", headers={"X-Session-Token": victim["session_token"]}).status_code == 401


def test_admin_reset_passphrase_weak_rejected(client, admin_session):
    _mk_user(client, "victim3")
    res = client.post(
        "/api/platform-admin/users/reset-passphrase",
        json={"username": "victim3", "new_passphrase": "short"},
        headers={"X-Session-Token": admin_session},
    )
    assert res.status_code == 422


def test_admin_delete_user(client, admin_session):
    _mk_user(client, "victim4")
    res = client.post(
        "/api/platform-admin/users/delete",
        json={"username": "victim4"},
        headers={"X-Session-Token": admin_session},
    )
    assert res.status_code == 200
    assert client.post("/api/accounts/check-username", json={"username": "victim4"}).json()["available"] is True


def test_admin_cannot_delete_self(client, admin_session):
    res = client.post(
        "/api/platform-admin/users/delete",
        json={"username": "bossadmin"},
        headers={"X-Session-Token": admin_session},
    )
    assert res.status_code == 409


def test_user_moderation_requires_admin(client, account):
    res = client.post(
        "/api/platform-admin/users/delete",
        json={"username": "whoever"},
        headers={"X-Session-Token": account["session_token"]},
    )
    assert res.status_code == 403


def test_status_expired_session_is_not_admin(client, admin_session):
    from tests.conftest import run
    from backend.crypto import hash_token
    from backend.database import get_db

    async def expire():
        async with get_db() as db:
            await db.execute("UPDATE account_sessions SET expires_at = ? WHERE token_hash = ?",
                             ("2000-01-01T00:00:00+00:00", hash_token(admin_session)))
            await db.commit()
    run(expire())
    res = client.get("/api/platform-admin/status", headers={"X-Session-Token": admin_session})
    assert res.json() == {"is_admin": False}
