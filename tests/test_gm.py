"""The event creator can answer as GM. Their availability, and only theirs, is
shown next to each result slot. Results present options; nothing is filtered."""
from tests.conftest import AVAIL_DATE, AVAIL_SLOT

OTHER_SLOT = AVAIL_SLOT + 1


def _submit(client, event_id, name, items, as_gm=None, admin_token=None):
    body = {"name": name, "availability": items}
    if as_gm is not None:
        body["as_gm"] = as_gm
    headers = {"X-Admin-Token": admin_token} if admin_token else {}
    return client.post(f"/api/events/{event_id}/submissions", json=body, headers=headers)


def _mark(slot, status="yes"):
    return {"date": AVAIL_DATE, "slot": slot, "status": status}


def _results(client, event_id):
    data = client.get(f"/api/events/{event_id}/results").json()
    return data, {s["slot"]: s for s in data["slots"]}


def test_no_gm_by_default(client, event_id):
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    data, slots = _results(client, event_id)
    assert data["has_gm"] is False
    assert slots[AVAIL_SLOT]["gm"] is None


def test_creator_answers_as_gm(client, event_id, admin_token):
    res = _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT), _mark(OTHER_SLOT, "maybe")],
                  as_gm=True, admin_token=admin_token)
    assert res.status_code == 201
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    _submit(client, event_id, "Bob", [_mark(AVAIL_SLOT + 2)])

    data, slots = _results(client, event_id)
    assert data["has_gm"] is True
    assert slots[AVAIL_SLOT]["gm"] == "yes"
    assert slots[OTHER_SLOT]["gm"] == "maybe"
    # A slot the GM didn't mark is still listed, flagged rather than dropped.
    assert slots[AVAIL_SLOT + 2]["gm"] == "no"


def test_unavailable_counts(client, event_id):
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    _submit(client, event_id, "Bob", [_mark(AVAIL_SLOT, "maybe")])
    _submit(client, event_id, "Cy", [_mark(OTHER_SLOT)])
    _, slots = _results(client, event_id)
    assert slots[AVAIL_SLOT]["unavailable"] == 1
    assert slots[OTHER_SLOT]["unavailable"] == 2


def test_only_the_creator_can_answer_as_gm(client, event_id):
    assert _submit(client, event_id, "Mallory", [_mark(AVAIL_SLOT)], as_gm=True).status_code == 403
    res = _submit(client, event_id, "Mallory", [_mark(AVAIL_SLOT)], as_gm=True,
                  admin_token="wrong")
    assert res.status_code == 403
    data, _ = _results(client, event_id)
    assert data["has_gm"] is False and data["respondent_count"] == 0  # nothing written


def test_admin_token_without_as_gm_changes_nothing(client, event_id, admin_token):
    _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT)], admin_token=admin_token)
    data, _ = _results(client, event_id)
    assert data["has_gm"] is False


def test_creator_can_stop_being_gm(client, event_id, admin_token):
    # A returning respondent without an account edits through PUT with their edit token.
    res = _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT)], as_gm=True,
                  admin_token=admin_token)
    res = client.put(f"/api/events/{event_id}/submissions",
                     json={"availability": [_mark(AVAIL_SLOT)], "as_gm": False},
                     headers={"X-Edit-Token": res.json()["edit_token"],
                              "X-Admin-Token": admin_token})
    assert res.status_code == 200
    data, slots = _results(client, event_id)
    assert data["has_gm"] is False and slots[AVAIL_SLOT]["gm"] is None


def test_unticking_for_another_name_keeps_the_gm(client, event_id, admin_token):
    _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT)], as_gm=True, admin_token=admin_token)
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)], as_gm=False, admin_token=admin_token)
    assert _results(client, event_id)[0]["has_gm"] is True


def test_gm_change_on_edit_needs_the_admin_token(client, event_id, admin_token):
    res = _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    res = client.put(f"/api/events/{event_id}/submissions",
                     json={"availability": [_mark(AVAIL_SLOT)], "as_gm": True},
                     headers={"X-Edit-Token": res.json()["edit_token"]})
    assert res.status_code == 403


def test_withdrawing_clears_the_gm(client, event_id, admin_token):
    res = _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT)], as_gm=True,
                  admin_token=admin_token)
    edit_token = res.json()["edit_token"]
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    assert client.delete(f"/api/events/{event_id}/submissions",
                         headers={"X-Edit-Token": edit_token}).status_code == 204
    data, slots = _results(client, event_id)
    assert data["has_gm"] is False and slots[AVAIL_SLOT]["gm"] is None


def test_other_respondents_stay_anonymous(client, event_id, admin_token):
    _submit(client, event_id, "Rick", [_mark(AVAIL_SLOT)], as_gm=True, admin_token=admin_token)
    _submit(client, event_id, "Ann", [_mark(AVAIL_SLOT)])
    text = client.get(f"/api/events/{event_id}/results").text
    assert "Ann" not in text and "Rick" not in text



def test_settings_ignore_keys_meant_for_the_bot(tmp_path, monkeypatch):
    """.env is shared with the Discord bot; its keys must not stop the web app."""
    from backend.config import Settings
    (tmp_path / ".env").write_text("SECRET_KEY=" + "b" * 64 + "\nDISCORD_TOKEN=x\nGAMETIME_TZ=UTC\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert Settings().secret_key == "b" * 64
