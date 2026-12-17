"""Named events, the default for new events: respondents see each other's names
next to their answers. Anonymous events keep every old guarantee."""
from tests.conftest import (AVAIL_DATE, AVAIL_SLOT, DAY_END_SLOT, DAY_START_SLOT, WIN_END,
                            WIN_START, get_db, run)


def _create(client, **extra):
    res = client.post("/api/events", json={
        "title": "Game night", "timezone": "America/Chicago",
        "window_start": WIN_START, "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT, "day_end_slot": DAY_END_SLOT, **extra,
    })
    assert res.status_code == 201
    return res.json()


def _answer(client, event_id, name, slot=AVAIL_SLOT, status="yes", **kwargs):
    res = client.post(f"/api/events/{event_id}/submissions", json={
        "name": name, "availability": [{"date": AVAIL_DATE, "slot": slot, "status": status}],
    }, **kwargs)
    assert res.status_code == 201, res.text
    return res.json()


def _slot(data, slot=AVAIL_SLOT):
    return next(s for s in data["slots"] if s["slot"] == slot)


def test_new_events_are_named_by_default(client):
    event = _create(client)
    assert client.get(f"/api/events/{event['event_id']}").json()["show_names"] is True


def test_named_results_show_who(client):
    eid = _create(client)["event_id"]
    _answer(client, eid, "Rick")
    _answer(client, eid, "Will", status="maybe")
    _answer(client, eid, "Tom", slot=AVAIL_SLOT + 1)
    data = client.get(f"/api/events/{eid}/results").json()
    assert data["show_names"] is True and data["respondents"] == ["Rick", "Tom", "Will"]
    slot = _slot(data)
    assert slot["yes_names"] == ["Rick"] and slot["maybe_names"] == ["Will"]
    assert slot["unavailable_names"] == ["Tom"] and slot["unavailable"] == 1


def test_named_gm_is_named(client):
    event = _create(client)
    res = client.post(f"/api/events/{event['event_id']}/submissions", json={
        "name": "Rick", "as_gm": True,
        "availability": [{"date": AVAIL_DATE, "slot": AVAIL_SLOT, "status": "yes"}],
    }, headers={"X-Admin-Token": event["admin_token"]})
    assert res.status_code == 201
    assert client.get(f"/api/events/{event['event_id']}/results").json()["gm_name"] == "Rick"


def test_anonymous_events_show_no_names(client):
    eid = _create(client, show_names=False)["event_id"]
    _answer(client, eid, "Rick")
    res = client.get(f"/api/events/{eid}/results")
    data = res.json()
    assert "Rick" not in res.text and data["show_names"] is False
    assert "respondents" not in data and "yes_names" not in _slot(data)


def test_names_are_encrypted_and_only_kept_when_named(client):
    named = _create(client)["event_id"]
    anon = _create(client, show_names=False)["event_id"]
    _answer(client, named, "Rick")
    _answer(client, anon, "Will")

    async def stored():
        async with get_db() as db:
            async with db.execute("SELECT event_id, name_enc FROM submissions") as cur:
                return {r["event_id"]: r["name_enc"] for r in await cur.fetchall()}
    rows = run(stored())
    assert rows[anon] is None
    assert rows[named] and "Rick" not in rows[named]


def test_events_from_before_the_choice_stay_anonymous(client):
    # Rows written without the column get the database default: anonymous.
    async def legacy():
        async with get_db() as db:
            await db.execute(
                "INSERT INTO events (id, title_enc, timezone, window_start, window_end, "
                "day_start_slot, day_end_slot, admin_token_hash, created_at) "
                "SELECT 'legacy', title_enc, timezone, window_start, window_end, "
                "day_start_slot, day_end_slot, admin_token_hash, created_at FROM events")
            await db.commit()
    _create(client)
    run(legacy())
    assert client.get("/api/events/legacy").json()["show_names"] is False


def test_mode_survives_copy_and_cannot_be_edited(client):
    event = _create(client, show_names=False)
    headers = {"X-Admin-Token": event["admin_token"]}
    copy = client.post(f"/api/events/{event['event_id']}/copy", headers=headers).json()
    assert client.get(f"/api/events/{copy['event_id']}").json()["show_names"] is False

    res = client.put(f"/api/events/{event['event_id']}", headers=headers, json={
        "title": "Renamed", "timezone": "America/Chicago", "show_names": True,
        "window_start": WIN_START, "window_end": WIN_END,
        "day_start_slot": DAY_START_SLOT, "day_end_slot": DAY_END_SLOT,
    })
    assert res.status_code == 200
    assert client.get(f"/api/events/{event['event_id']}").json()["show_names"] is False


def test_deleting_an_account_removes_its_name(client):
    eid = _create(client)["event_id"]
    res = client.post(f"/api/events/{eid}/submissions", json={
        "name": "rickgm", "register": True, "email": "rick@example.com",
        "passphrase": "longenough1",
        "availability": [{"date": AVAIL_DATE, "slot": AVAIL_SLOT, "status": "yes"}],
    })
    session = res.json()["session_token"]
    assert client.delete("/api/accounts/me", headers={"X-Session-Token": session}).status_code in (200, 204)
    data = client.get(f"/api/events/{eid}/results").json()
    assert data["respondents"] == ["Someone"] and _slot(data)["yes"] == 1
