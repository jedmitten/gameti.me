"""Discord bot: grid building, outlook, rendering, store and extraction plumbing.
No Discord or Anthropic calls; extraction uses a fake client."""
import asyncio
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from bot.extract import ExtractionRefused, extract, transcript
from bot.grid import (DISCORD_EPOCH_MS, best_date, build_grid, date_detail, outlook_text,
                      person_summary)
from bot.main import REACTION, parse_day, reaction_targets
from bot.models import Answer, ChatMessage, Extraction, Override, Roster
from bot.render import render_png
from bot.store import Store

TODAY = date(2026, 12, 17)
JED, JOSH, RICK, CHUCK, WILL = (
    "Jed (Haruki)", "Josh (Himeji)", "Rick (GM)", "Chuck (Hochi)", "Will (Raiko)")


def a(person, day, status, inferred=False, note="", mid="1"):
    return Answer(person=person, date=day, status=status, inferred=inferred,
                  note=note, message_id=mid)


@pytest.fixture
def ext():
    """The Fate's Path thread as of Nov 30, matching the original graphic."""
    return Extraction(
        session_label="next session after the Dec 12 game",
        last_session_date="2026-11-14",
        people=[JED, JOSH, RICK, CHUCK, WILL],
        required_people=[RICK],
        candidate_dates=["2026-12-11", "2026-12-12", "2026-12-18", "2026-12-19",
                         "2026-12-26", "2027-01-02", "2027-01-08", "2027-01-09"],
        answers=[
            a(JED, "2026-12-11", "yes"), a(JED, "2026-12-12", "yes"),
            a(RICK, "2026-12-11", "maybe"), a(RICK, "2026-12-12", "maybe"),
            a(CHUCK, "2026-12-18", "no"), a(CHUCK, "2026-12-19", "no"),
            a(CHUCK, "2026-12-26", "maybe"), a(RICK, "2026-12-26", "yes"),
            a(JED, "2027-01-02", "yes"), a(RICK, "2027-01-02", "yes"),
            a(CHUCK, "2027-01-02", "yes"),
            a(JED, "2027-01-08", "yes"), a(JOSH, "2027-01-08", "yes", mid="10"),
            a(RICK, "2027-01-08", "maybe", note="prefers the 9th"),
            a(CHUCK, "2027-01-08", "yes", inferred=True, mid="10"), a(WILL, "2027-01-08", "yes"),
            a(JED, "2027-01-09", "yes", inferred=True, mid="10"),
            a(JOSH, "2027-01-09", "yes", mid="10"),
            a(RICK, "2027-01-09", "yes"), a(CHUCK, "2027-01-09", "yes", inferred=True, mid="10"),
            a(WILL, "2027-01-09", "maybe", note="son has an event; checking", mid="20"),
        ],
        confirmed_date="",
        proposed_time="6pm at Tom's",
        open_question="Will, on whether his son's event conflicts with Sat Jan 9",
    )


# ── grid ─────────────────────────────────────────────────────────────────

def test_grid_keeps_two_past_dates_and_all_future(ext):
    grid = build_grid(ext, [], TODAY)
    assert grid.dates == ext.candidate_dates  # 2 past + 6 future, all kept
    assert grid.is_past("2026-12-12") and not grid.is_past("2026-12-18")


def test_old_past_dates_drop_off(ext):
    ext.candidate_dates.insert(0, "2026-11-01")
    grid = build_grid(ext, [], TODAY)
    assert "2026-11-01" not in grid.dates


def test_unanswered_cell_is_blank(ext):
    grid = build_grid(ext, [], TODAY)
    assert grid.cell(JOSH, "2026-12-26").status is None


def test_override_beats_inference(ext):
    grid = build_grid(ext, [Override(CHUCK, "2027-01-08", "no", "work trip")], TODAY)
    cell = grid.cell(CHUCK, "2027-01-08")
    assert (cell.status, cell.inferred, cell.explicit) == ("no", False, True)


def test_override_adds_new_person_and_date(ext):
    grid = build_grid(ext, [Override("Tom", "2027-01-16", "yes")], TODAY)
    assert "Tom" in grid.people and "2027-01-16" in grid.dates


def test_garbage_dates_are_dropped(ext):
    ext.answers.append(a(WILL, "sometime soon", "yes"))
    grid = build_grid(ext, [], TODAY)
    assert "sometime soon" not in grid.dates


# ── outlook ──────────────────────────────────────────────────────────────

def test_best_date_avoids_no_and_breaks_ties_early(ext):
    # Jan 8 and Jan 9 both have 4 yes + 1 maybe; Dec 18/19 have a "no".
    assert best_date(build_grid(ext, [], TODAY)).date == "2027-01-08"


def test_a_no_knocks_a_date_out(ext):
    grid = build_grid(ext, [Override(WILL, "2027-01-08", "no")], TODAY)
    assert best_date(grid).date == "2027-01-09"


def test_outlook_text_names_blockers(ext):
    text = outlook_text(build_grid(ext, [], TODAY), ext)
    assert "**No date yet** (proposed: 6pm at Tom's). Here's how each one looks:" in text
    assert "Best fit" not in text   # options, not decisions
    assert "maybe: Raiko" in text  # short names come from the parentheses
    assert "Waiting on: Will" in text


def test_outlook_text_when_confirmed(ext):
    ext.confirmed_date = "2027-01-09"
    assert "🎲 **Game on: Sat Jan 9, 6pm at Tom's!**" in \
        outlook_text(build_grid(ext, [], TODAY), ext)


def test_outlook_text_with_nothing_upcoming():
    empty = Extraction(session_label="", last_session_date="", people=[], candidate_dates=[], answers=[], confirmed_date="",
                       proposed_time="", open_question="")
    assert "No upcoming dates" in outlook_text(build_grid(empty, [], TODAY), empty)


# ── render ───────────────────────────────────────────────────────────────

def test_render_is_png(ext):
    png = render_png(build_grid(ext, [], TODAY))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000


# ── store ────────────────────────────────────────────────────────────────

def test_store_round_trip(tmp_path, ext):
    s = Store(tmp_path / "bot.sqlite")
    s.watch("g1", "c1")
    s.set_status_message("c1", "m9")
    assert s.watched() == {"c1": "m9"}

    s.set_override("c1", Override(JED, "2027-01-09", "maybe", "late"))
    s.set_override("c1", Override(JED, "2027-01-09", "yes"))
    [o] = s.overrides("c1")
    assert (o.person, o.date, o.status, o.note, o.user_id) == (JED, "2027-01-09", "yes", "", JED)
    s.clear_override("c1", JED, "2027-01-09")  # no user id given: keyed on the name
    assert s.overrides("c1") == []

    s.save_extraction("c1", "last", ext)
    assert s.extraction("c1") == ("last", ext)
    s.unwatch("c1")
    assert s.watched() == {}


# ── dates ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("2027-01-09", date(2027, 1, 9)),
    ("Jan 9", date(2027, 1, 9)),        # already passed this year -> next year
    ("december 20", date(2026, 12, 20)),
    ("12/17", date(2026, 12, 17)),      # today counts
])
def test_parse_day(text, expected):
    assert parse_day(text, TODAY) == expected


def test_parse_day_rejects_nonsense():
    with pytest.raises(ValueError):
        parse_day("next-ish", TODAY)


# ── extraction plumbing ──────────────────────────────────────────────────

class FakeMessages:
    def __init__(self, result):
        self.result, self.kwargs = result, None

    async def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.result


def fake_client(result):
    messages = FakeMessages(result)
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


MSGS = [
    ChatMessage("1", "Hida Himeji (Josh)", "2026-11-29 18:03 Sun",
                "How about Fri Jan 8, 6pm at Tom's?"),
    ChatMessage("2", "Isawa Raiko (Will)", "2026-11-30 06:57 Mon",
                "My son has an event that day,\nI'll check", reply_to="1"),
]


def test_transcript_format():
    assert transcript(MSGS).splitlines() == [
        "[1] 2026-11-29 18:03 Sun Hida Himeji (Josh): How about Fri Jan 8, 6pm at Tom's?",
        "[2] 2026-11-30 06:57 Mon Isawa Raiko (Will) (reply to 1): "
        "My son has an event that day, / I'll check",
    ]


def test_extract_sends_today_and_returns_parsed(ext):
    client, messages = fake_client(SimpleNamespace(stop_reason="end_turn", parsed_output=ext))
    out = asyncio.run(extract(client, MSGS, TODAY, "scheduling"))
    assert out is ext
    prompt = messages.kwargs["messages"][0]["content"]
    assert "Today is 2026-12-17 (Thursday)" in prompt and "#scheduling" in prompt
    assert messages.kwargs["output_format"] is Extraction


def test_extract_raises_on_refusal():
    client, _ = fake_client(SimpleNamespace(stop_reason="refusal", parsed_output=None))
    with pytest.raises(ExtractionRefused):
        asyncio.run(extract(client, MSGS, TODAY))


# ── session + per-person replies ─────────────────────────────────────────

def test_outlook_leads_with_the_session(ext):
    text = outlook_text(build_grid(ext, [], TODAY), ext)
    assert text.startswith("**Next session after the Dec 12 game**\n")


def test_person_summary_covers_every_upcoming_date(ext):
    s = person_summary(build_grid(ext, [], TODAY), WILL)
    assert s == ("**Will (Raiko)** is available Fri Jan 8. "
                 "Maybe Sat Jan 9 (son has an event; checking). "
                 "No answer yet for Fri Dec 18, Sat Dec 19, Sat Dec 26 and Sat Jan 2.")


def test_person_summary_flags_inferred(ext):
    s = person_summary(build_grid(ext, [], TODAY), JED)
    assert "Sat Jan 9 (someone said this for them)" in s


def test_person_summary_with_only_nos(ext):
    ext.answers = [x for x in ext.answers if x.person != CHUCK or x.status == "no"]
    s = person_summary(build_grid(ext, [], TODAY), CHUCK)
    assert s.startswith("**Chuck (Hochi)** isn't available for any proposed date yet. "
                        "Not Fri Dec 18 and Sat Dec 19.")


def test_person_summary_reflects_explicit_answer(ext):
    grid = build_grid(ext, [Override(WILL, "2027-01-09", "yes")], TODAY)
    assert person_summary(grid, WILL).startswith(
        "**Will (Raiko)** is available Fri Jan 8 and Sat Jan 9.")


def test_reaction_marks_messages_that_gave_availability(ext):
    # 10 spoke for several people about Jan 8/9; 20 is Will's own maybe.
    targets = reaction_targets(ext, build_grid(ext, [], TODAY))
    assert {"10", "20"} <= targets and REACTION == "📅"


def test_no_reaction_for_past_dates_only(ext):
    ext.answers = [a(RICK, "2026-12-11", "yes", mid="30")]
    assert reaction_targets(ext, build_grid(ext, [], TODAY)) == set()


def test_date_detail_lists_everyone(ext):
    text = date_detail(build_grid(ext, [], TODAY), "2027-01-09")
    assert text.splitlines()[0] == "**Sat Jan 9**"
    assert "🤔 Will (Raiko): maybe, son has an event; checking" in text
    assert "✅ Chuck (Hochi): yes (inferred, unconfirmed)" in text


# ── Discord components ───────────────────────────────────────────────────

def test_date_picker_and_buttons(ext):
    from bot.main import MY_ANSWERS, PICK_DATE, SET_PREFIX, answer_buttons, status_controls

    async def build():
        picker = status_controls(build_grid(ext, [], TODAY))
        buttons = answer_buttons("2027-01-09")
        return picker, buttons

    picker, buttons = asyncio.run(build())
    select, mine = picker.children
    assert select.custom_id == PICK_DATE and mine.custom_id == MY_ANSWERS
    assert [o.value for o in select.options][-2:] == ["2027-01-08", "2027-01-09"]
    assert "2026-12-11" not in [o.value for o in select.options]  # past dates aren't pickable
    assert [b.custom_id for b in buttons.children] == [
        f"{SET_PREFIX}2027-01-09:yes", f"{SET_PREFIX}2027-01-09:maybe", f"{SET_PREFIX}2027-01-09:no"]


# ── chat vs. explicit answers, date rules, notes, identity ───────────────


def snowflake(when: datetime) -> str:
    """A Discord message id sent at `when`."""
    return str((int(when.timestamp() * 1000) - DISCORD_EPOCH_MS) << 22)


DEC16 = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
DEC17 = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)


def test_newer_chat_beats_an_older_click(ext):
    ext.answers.append(a(WILL, "2027-01-16", "no", mid=snowflake(DEC17)))
    click = Override(WILL, "2027-01-16", "yes", user_id="7", at=DEC16.isoformat())
    assert build_grid(ext, [click], TODAY).cell(WILL, "2027-01-16").status == "no"


def test_newer_click_beats_older_chat(ext):
    ext.answers.append(a(WILL, "2027-01-16", "no", mid=snowflake(DEC16)))
    click = Override(WILL, "2027-01-16", "yes", user_id="7", at=DEC17.isoformat())
    cell = build_grid(ext, [click], TODAY).cell(WILL, "2027-01-16")
    assert (cell.status, cell.explicit) == ("yes", True)


def test_someone_else_speaking_never_beats_a_click(ext):
    ext.answers.append(a(WILL, "2027-01-16", "no", inferred=True, mid=snowflake(DEC17)))
    click = Override(WILL, "2027-01-16", "yes", user_id="7", at=DEC16.isoformat())
    assert build_grid(ext, [click], TODAY).cell(WILL, "2027-01-16").status == "yes"


def _five(answers, cands=("2027-01-08", "2027-01-16")):
    return Extraction(session_label="", last_session_date="", people=[JED, JOSH, RICK, CHUCK, WILL],
                      required_people=[RICK], candidate_dates=list(cands), answers=answers,
                      confirmed_date="", proposed_time="", open_question="")


def test_one_absence_beats_a_date_nobody_answered():
    ext = _five([a(p, "2027-01-08", "yes") for p in (JED, JOSH, RICK, CHUCK)]
                + [a(WILL, "2027-01-08", "no")])
    assert best_date(build_grid(ext, [], TODAY)).date == "2027-01-08"


def test_gm_out_kills_the_date():
    ext = _five([a(p, "2027-01-08", "yes") for p in (JED, JOSH, CHUCK, WILL)]
                + [a(RICK, "2027-01-08", "no"), a(JED, "2027-01-16", "yes")])
    grid = build_grid(ext, [], TODAY)
    assert best_date(grid).date == "2027-01-16"
    text = outlook_text(grid, ext)
    assert "⚠️ GM GM out" in text  # Rick (GM) -> "GM"
    assert "Fri Jan 8" in text      # flagged, still listed


def test_two_players_out_kills_the_date_and_says_so():
    ext = _five([a(JED, "2027-01-08", "no"), a(JOSH, "2027-01-08", "no")], cands=["2027-01-08"])
    grid = build_grid(ext, [], TODAY)
    assert best_date(grid) is None
    text = outlook_text(grid, ext)
    assert "⚠️ 2 players out (this group plans for at most 1)" in text
    assert "Fri Jan 8" in text


def test_yes_note_is_kept(ext):
    grid = build_grid(ext, [Override(JOSH, "2027-01-09", "yes", "can stay till 10")], TODAY)
    assert "Sat Jan 9 (can stay till 10)" in person_summary(grid, JOSH)


def test_bad_confirmed_date_does_not_crash(ext):
    ext.confirmed_date = "TBD"
    assert "No date yet" in outlook_text(build_grid(ext, [], TODAY), ext)


def test_override_follows_user_id_across_nickname_change(tmp_path):
    s = Store(tmp_path / "bot.sqlite")
    s.set_override("c", Override("Will (Raiko)", "2027-01-09", "yes", user_id="7"))
    s.set_override("c", Override("Will (Raiko the Bold)", "2027-01-09", "no", user_id="7"))
    [o] = s.overrides("c")
    assert (o.user_id, o.person, o.status) == ("7", "Will (Raiko the Bold)", "no")
    s.clear_override("c", "7", "2027-01-09")
    assert s.overrides("c") == []


# ── the Discord client, driven with fakes ────────────────────────────────

class FakeReaction:
    def __init__(self, emoji, me):
        self.emoji, self.me = emoji, me


class FakeMsg:
    def __init__(self, id, content, author="Will (Raiko)", user_id=7, bot=False, reacted=False):
        self.id, self.content, self.clean_content = id, content, content
        self.author = SimpleNamespace(display_name=author, id=user_id, bot=bot)
        self.reactions = [FakeReaction(REACTION, True)] if reacted else []
        self.edited_at, self.reference = None, None
        self.created_at = DEC16
        self.channel = SimpleNamespace(id=5)
        self.added, self.removed = 0, 0

    async def add_reaction(self, emoji):
        self.added += 1
        self.reactions = [FakeReaction(emoji, True)]

    async def remove_reaction(self, emoji, user):
        self.removed += 1
        self.reactions = []


class FakeChannel:
    def __init__(self, msgs):
        self.id, self.name, self.msgs = 5, "scheduling", msgs

    def history(self, limit):
        async def gen():
            for m in reversed(self.msgs):
                yield m
        return gen()


def make_bot(tmp_path, ext_for_call):
    from bot.main import GameTimeBot
    calls = []

    async def extractor(messages, day, channel_name="", gms=()):
        calls.append(day)
        return ext_for_call()

    store = Store(tmp_path / "bot.sqlite")
    store.watch("g", "5")
    return GameTimeBot(store, extractor), calls


def test_own_status_edit_does_not_trigger_a_refresh(tmp_path):
    async def run():
        bot, _ = make_bot(tmp_path, lambda: _five([]))
        mine = SimpleNamespace(channel_id=5, message=SimpleNamespace(author=SimpleNamespace(bot=True)))
        await bot.on_raw_message_edit(mine)
        assert 5 not in bot._pending
        theirs = SimpleNamespace(channel_id=5, message=SimpleNamespace(author=SimpleNamespace(bot=False)))
        await bot.on_raw_message_edit(theirs)
        assert 5 in bot._pending
        bot._pending[5].cancel()
    asyncio.run(run())


def test_reactions_mark_the_first_message_and_are_idempotent(tmp_path):
    cited = FakeMsg(101, "I can do Jan 16")
    chatter = FakeMsg(102, "lol", reacted=True)  # reacted earlier, no longer counted
    ext = _five([a(WILL, "2027-01-16", "yes", mid="101")])

    async def run():
        bot, calls = make_bot(tmp_path, lambda: ext)
        channel = FakeChannel([cited, chatter])
        for _ in range(2):
            read = await bot.read_channel(channel)
            await bot.mark_reactions(read, bot.grid(5, read))
        return calls
    calls = asyncio.run(run())
    assert (cited.added, chatter.removed) == (1, 1)
    assert len(calls) == 1  # second pass reused the cached extraction


def test_a_new_day_rereads_the_channel(tmp_path, monkeypatch):
    import bot.main as main

    async def run():
        bot, calls = make_bot(tmp_path, lambda: _five([]))
        channel = FakeChannel([FakeMsg(101, "hi")])
        monkeypatch.setattr(main, "today", lambda: date(2026, 12, 17))
        await bot.read_channel(channel)
        monkeypatch.setattr(main, "today", lambda: date(2026, 12, 18))
        await bot.read_channel(channel)
        return calls
    assert asyncio.run(run()) == [date(2026, 12, 17), date(2026, 12, 18)]


def test_saved_answer_uses_current_nickname(tmp_path):
    async def run():
        bot, _ = make_bot(tmp_path, lambda: _five([]))
        bot.store.set_override("5", Override("Will (old nick)", "2027-01-16", "yes", user_id="7"))
        read = await bot.read_channel(FakeChannel([FakeMsg(101, "hi", author=WILL, user_id=7)]))
        return bot.grid(5, read)
    grid = asyncio.run(run())
    assert grid.cell(WILL, "2027-01-16").status == "yes"
    assert "Will (old nick)" not in grid.people


def test_interaction_failure_tells_the_user(tmp_path):
    from bot.main import FAILED

    async def boom(*args, **kwargs):
        raise RuntimeError("API down")

    async def run():
        bot, _ = make_bot(tmp_path, lambda: _five([]))
        bot.extractor = boom
        sent = []

        async def send(text, **kwargs):
            sent.append(text)
        interaction = SimpleNamespace(channel=FakeChannel([FakeMsg(101, "hi")]), channel_id=5,
                                      followup=SimpleNamespace(send=send))
        assert await bot._grid_or_say_sorry(interaction) is None
        return sent
    assert asyncio.run(run()) == [FAILED]


# ── roster: registered GMs, players and rules ────────────────────────────

def test_registered_gm_replaces_the_guess():
    # The model guessed Rick; the channel registered Jed as GM instead.
    ext = _five([a(JED, "2027-01-08", "no"), a(RICK, "2027-01-08", "no")], cands=["2027-01-08",
                                                                                "2027-01-16"])
    grid = build_grid(ext, [], TODAY, Roster(gms=(JED,)))
    assert grid.roster.gms == (JED,) and not grid.roster.guessed
    assert best_date(grid).date == "2027-01-16"   # Jed out, so no game on the 8th
    assert "guessed" not in outlook_text(grid, ext)


def test_guessed_gm_is_flagged(ext):
    text = outlook_text(build_grid(ext, [], TODAY), ext)
    assert "Looks like GM is GM. (GM: `/gametime role` to confirm.)" in text


def test_co_gms_any_one_is_enough():
    ext = _five([a(RICK, "2027-01-08", "no"), a(JED, "2027-01-08", "yes")], cands=["2027-01-08"])
    both = Roster(gms=(RICK, JED), gms_needed="all")
    assert best_date(build_grid(ext, [], TODAY, both)) is None
    either = Roster(gms=(RICK, JED), gms_needed="any")
    assert best_date(build_grid(ext, [], TODAY, either)).date == "2027-01-08"


def test_co_gms_any_still_needs_one():
    ext = _five([a(RICK, "2027-01-08", "no"), a(JED, "2027-01-08", "no")], cands=["2027-01-08"])
    assert best_date(build_grid(ext, [], TODAY, Roster(gms=(RICK, JED), gms_needed="any"))) is None


def test_max_absent_is_per_channel():
    ext = _five([a(JOSH, "2027-01-08", "no"), a(CHUCK, "2027-01-08", "no")], cands=["2027-01-08"])
    assert best_date(build_grid(ext, [], TODAY, Roster(gms=(RICK,), max_absent=1))) is None
    assert best_date(build_grid(ext, [], TODAY, Roster(gms=(RICK,), max_absent=2))) is not None


def test_a_gm_out_does_not_count_as_an_absent_player():
    ext = _five([a(RICK, "2027-01-08", "no"), a(JOSH, "2027-01-08", "no")], cands=["2027-01-08"])
    grid = build_grid(ext, [], TODAY, Roster(gms=(RICK, JED), gms_needed="any", max_absent=1))
    assert best_date(grid).date == "2027-01-08"


def test_registered_silent_player_shows_up(ext):
    grid = build_grid(ext, [], TODAY, Roster(gms=(RICK,), players=("Tom",)))
    assert "Tom" in grid.people
    assert "Tom" in outlook_text(grid, ext)   # listed under "no answer"


def test_store_roster_round_trip(tmp_path):
    s = Store(tmp_path / "bot.sqlite")
    assert s.roster("c") == Roster()
    s.set_role("c", "1", "Rick", "gm")
    s.set_role("c", "2", "Jed", "gm")
    s.set_role("c", "3", "Will", "player")
    s.set_role("other", "9", "Someone", "gm")   # another channel's campaign
    s.set_rules("c", gms_needed="any")
    s.set_rules("c", max_absent=2)
    r = s.roster("c", names={"3": "Will (Raiko)"})  # current nickname wins
    assert r == Roster(gms=("Rick", "Jed"), players=("Will (Raiko)",), gms_needed="any",
                       max_absent=2)
    s.set_role("c", "2", "Jed", None)
    s.set_role("c", "1", "Rick", "player")
    assert s.roster("c").gms == ()


def test_who_can_change_the_roster(tmp_path):
    from bot.main import can_manage_roster
    s = Store(tmp_path / "bot.sqlite")

    def who(user_id, manage=False):
        return SimpleNamespace(user=SimpleNamespace(id=user_id),
                               permissions=SimpleNamespace(manage_channels=manage))
    assert can_manage_roster(s, "c", who(5))           # nobody registered yet: anyone
    s.set_role("c", "1", "Rick", "gm")
    assert can_manage_roster(s, "c", who(1))           # the GM
    assert not can_manage_roster(s, "c", who(5))       # a player
    assert can_manage_roster(s, "c", who(5, manage=True))  # a server admin


def test_bot_grid_uses_the_channel_roster(tmp_path):
    async def run():
        bot, _ = make_bot(tmp_path, lambda: _five([a(RICK, "2027-01-08", "no")],
                                                  cands=["2027-01-08"]))
        bot.store.set_role("5", "7", "old nick", "gm")
        read = await bot.read_channel(FakeChannel([FakeMsg(101, "hi", author=WILL, user_id=7)]))
        return bot.grid(5, read)
    grid = asyncio.run(run())
    assert grid.roster.gms == (WILL,)        # registered GM, under their current name
    assert best_date(grid).date == "2027-01-08"  # Rick is just a player here


def test_everyone_in_and_gm_in_are_flagged():
    ext = _five([a(p, "2027-01-08", "yes") for p in (JED, JOSH, RICK, CHUCK, WILL)]
                + [a(RICK, "2027-01-16", "yes")])
    lines = outlook_text(build_grid(ext, [], TODAY, Roster(gms=(RICK,))), ext).splitlines()
    jan8 = next(l for l in lines if "Fri Jan 8" in l)
    jan16 = next(l for l in lines if "Sat Jan 16" in l)
    assert jan8.startswith("- Fri Jan 8: 🎉 everyone's in") and "🎲 GM in" in jan8
    assert "everyone's in" not in jan16 and "🎲 GM in" in jan16   # facts only, no pick


def test_answer_buttons_read_naturally():
    from bot.main import answer_buttons

    async def build():
        return [b.label for b in answer_buttons("2027-01-09").children]
    assert asyncio.run(build()) == ["✅ I'm in", "🤔 Maybe", "❌ Can't"]


def test_dotenv_fills_only_missing_vars(tmp_path, monkeypatch):
    from bot.main import _load_dotenv
    env = tmp_path / ".env"
    env.write_text("# comment\nGT_A=from-file\nGT_B='quoted'\n\nGT_C=from-file\n")
    monkeypatch.setenv("GT_C", "real")
    monkeypatch.delenv("GT_A", raising=False)
    monkeypatch.delenv("GT_B", raising=False)
    _load_dotenv(str(env))
    import os
    assert (os.environ["GT_A"], os.environ["GT_B"], os.environ["GT_C"]) == \
        ("from-file", "quoted", "real")
    monkeypatch.delenv("GT_A")
    monkeypatch.delenv("GT_B")


# ── Live-test fixes (Whiskey Ninjas, Dec 17) ─────────────────────────────

def test_waiting_on_is_not_doubled():
    from bot.grid import waiting_on
    assert waiting_on("Waiting on Will for Jan 9.") == "Waiting on Will for Jan 9."
    assert waiting_on("Will hasn't answered Jan 9.") == "Waiting on: Will hasn't answered Jan 9."


def _live(people, answers):
    return Extraction(session_label="", last_session_date="", people=people,
                      candidate_dates=["2027-01-02"], answers=answers, confirmed_date="",
                      proposed_time="", open_question="")


def test_one_person_is_not_everyone():
    one = _live(["Lughead"], [a("Lughead", "2027-01-02", "yes")])
    assert "everyone" not in outlook_text(build_grid(one, [], date(2026, 12, 17)), one)
    two = _live(["Lughead", "Will"], [a("Lughead", "2027-01-02", "yes"),
                                      a("Will", "2027-01-02", "yes")])
    assert "everyone's in" in outlook_text(build_grid(two, [], date(2026, 12, 17)), two)


def test_legend_fits_with_few_dates():
    import io
    from PIL import Image
    one = _live(["Lughead"], [a("Lughead", "2027-01-02", "yes")])
    width = Image.open(io.BytesIO(render_png(build_grid(one, [], date(2026, 12, 17))))).width
    assert width > 560 * 2   # wider than the old minimum, so "Faded = date passed" fits


def test_model_is_told_the_registered_gms():
    seen = {}

    class Client:
        class beta:
            class messages:
                @staticmethod
                async def parse(**kw):
                    seen.update(kw)
                    return type("R", (), {"stop_reason": "end_turn",
                                          "parsed_output": _live([], [])})
    asyncio.run(extract(Client, [], date(2026, 12, 17), "scheduling", ("Lughead",)))
    assert "Registered GM: Lughead." in seen["messages"][0]["content"]
