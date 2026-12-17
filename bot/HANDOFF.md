# Discord bot: session handoff (2026-12-17)

## Goal
A Discord bot for Jed's L5R group (server "Fate's Path", channel #scheduling).
It mirrors a grid graphic first made by hand in a Claude desktop session, which
read the Discord thread through the Interceptor browser tool. In a channel the
bot is installed in, it should:
1. Infer which session is being scheduled, from past and future dates.
2. Read each person's availability from chat.
3. ~~Reply~~ React 📅 to each message that gave availability (Jed's call: replies
   are too noisy). "<user> is available ..." is behind the grid's **My answers** button.
4. `/gametime next` posts text plus a graphical, interactive calendar.

## Decisions from the Dec 17 review (Jed)
- GMs and players are registered per channel (`/gametime role`, `/gametime rules`,
  `/gametime roster`); co-GMs supported (gms_needed all|any). Default rules: every
  GM required, one absent player OK. In Fate's Path the GM is Rick: register him
  once the bot is live. With no GM registered, the model's guess is used and flagged.
- 📅 reaction instead of replies. The people × dates grid counts as the calendar.
- Options, not decisions: the outlook lists every date with its facts and flags
  (⚠️ GM out, ⚠️ too many players out, 🎉 everyone's in, 🎲 GM in). It never picks.
- The group doesn't use reactions or polls to answer, so only chat is read.
- **The group hasn't been told their chat goes to Anthropic's API. Tell them
  before `/gametime watch`.** It may move to a local model later: swap
  `ClaudeExtractor` (bot/extract.py) for any async callable that returns an `Extraction`.

## Fixed in review (each has a regression test in tests/test_bot.py)
Self-edit refresh loop; old clicks beating newer chat; date ranking that let an
unanswered date beat a nearly full one; first message never answered and lost
replies (the reply cursor is gone, reactions are idempotent); yes notes
dropped; answers keyed by display name (now Discord user id); stuck
"thinking..." on API errors; no re-inference when the day changes; mentions
sent as `<@id>`; a crash on a non-date `confirmed_date`; the empty-token restart
loop (the bot service is now behind the Compose profile `bot`).

## Eval
`data/eval/scheduling.json` holds the real thread (41 messages, Nov 28 to Dec 17),
exported via Interceptor; `data/eval/expected.json` holds the hand-checked answers.
Both are gitignored. Run `python -m evals.bot_extraction --runs 3` (needs
ANTHROPIC_API_KEY; about $0.05 a run). Not run yet.

## Status: built, tested offline, never run live
- All 4 asks are built; `tests/test_bot.py` passes (57 tests). Committed on
  `jedmitten/ui_v2`, PR #10.
- Never run against real Discord or the Claude API. Blocked on credentials:
  `DISCORD_TOKEN`, `ANTHROPIC_API_KEY`, and Message Content Intent turned on
  in the Developer Portal. Setup and permissions: README.md § "Discord bot (group mode)".

## Files (all new unless noted)
- `bot/models.py`: ChatMessage, Answer, Extraction (session_label,
  last_session_date, people, required_people, candidate_dates, answers,
  confirmed_date, proposed_time, open_question), Override, Roster.
- `bot/extract.py`: one `client.beta.messages.parse` call: claude-opus-5-5,
  effort low, `output_format=Extraction`, refusal fallback
  (`server-side-fallback-2026-07-01`, `fallbacks="default"`). SYSTEM prompt
  holds the session-inference and inference rules.
- `bot/grid.py`: build_grid (an override beats the chat unless the person said
  something newer; keeps 2 past dates plus all future, max 10), date_outlooks
  (flags rule breaks), outlook_text, person_summary (the "is available" text),
  date_detail. `best_date` is used only by the eval.
- `bot/render.py`: Pillow PNG at 2x, styled like the original graphic. To see a
  sample, render the test fixture.
- `bot/store.py`: SQLite `data/bot.sqlite`. Tables: watch (status_message_id),
  override (keyed by Discord user id), role and rules (the per-channel roster),
  extraction (cache keyed on day, last message id, count and edit stamp).
- `bot/main.py`: discord.py client, plus parse_day and reaction_targets.
  - Commands: `/gametime watch|unwatch|next|set|clear|role|roster|rules`.
  - 📅 goes on messages cited by an answer for an upcoming date, and comes off
    when they stop being cited.
  - The status message is pinned and edited in place.
  - The date picker and buttons are handled in `on_interaction` by custom_id
    (`gt:pick`, `gt:me`, `gt:set:<date>:<status>`), so they survive restarts.
  - Env (read from the environment, or `.env` when run as `python -m bot.main`):
    `GAMETIME_TZ` (America/Los_Angeles), `GAMETIME_DEBOUNCE_SECONDS` (20),
    `GAMETIME_HISTORY_LIMIT` (300), `GAMETIME_BOT_DB` (data/bot.sqlite).
- Modified: `Dockerfile` (fonts-dejavu-core, COPY bot/),
  `docker-compose.yml` (a `gametime-bot` service), `requirements.txt`
  (discord.py 2.7.1, anthropic 2.22.0, pillow 13.0.0), `.env.example`,
  `README.md`.

## Design decisions
- Group mode shows names, so it is kept apart from the web app's
  anonymous-by-design events: separate DB, no backend imports.
- `/gametime watch` posts publicly that the chat is read by the model.
- Discord can't do hover. "Interactive" means a select menu of dates, then
  ephemeral details plus Yes / Maybe / Can't buttons.

## Known gaps / next steps
1. Live test: create the app (README setup steps), then `/gametime watch` in a
   test channel and `/gametime role @Rick1138 GM`.
2. Check extraction quality against the real #scheduling thread (expected:
   Jan 8 vs Jan 9, waiting on Will). Tune the SYSTEM prompt if needed.
3. Cost: one Opus call per chat burst over up to 300 messages. Consider a
   cheaper model or incremental extraction if that's too much.
4. No DB migration: adding a column to an existing bot.sqlite needs an ALTER.
   Fine for now, since nothing is deployed.
5. Possible later: a scheduled outlook post (for example, a daily digest when
   something changed), and auto-watch by channel name.
