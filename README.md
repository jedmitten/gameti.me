# GameTime

A collaborative scheduling tool for small groups, like a tabletop campaign. No account required to participate — anyone with a link can mark their availability as **Yes** or **Maybe** per time slot (anything left unmarked is treated as unavailable). Each event is either **named** (the default: everyone sees who can make which time) or **anonymous** (only totals, never names or individual answers).

## Features

- **No login required to respond** — share a link, anyone can participate
- **Yes / Maybe per half hour** — richer than binary availability; every time is shown with who (or how many) can make it, and the group decides
- **Named or anonymous, per event** — named by default so the group sees who's in; anonymous events show only counts, to everyone, at every privilege level
- **Optional persistent accounts** — reserve a username across events; OAuth-free, email + passphrase only
- **Encrypted at rest** — AES-256-GCM on all PII fields, Argon2id for passwords, HMAC-SHA256 for lookups; keys never touch the DB
- **No third-party scripts** — Alpine.js self-hosted, no CDN calls at runtime
- **API-first** — every action goes through a documented REST API; frontend is a thin Alpine.js layer

---

## Architecture

The frontend is a thin Alpine.js layer that talks to the FastAPI backend entirely
over the REST API routes labeled on the arrows below (all prefixed `/api`). The
backend handles encryption and persistence; the frontend never touches the database.

```mermaid
flowchart LR
  subgraph FE["Frontend — Alpine.js, no build step"]
    IDX["index.html<br/>create.js"]
    EVT["event.html<br/>event.js"]
    ADM["admin.html<br/>admin.js"]
    ME["me.html<br/>me.js"]
    PA["platform_admin.html<br/>platform_admin.js"]
  end

  subgraph BE["Backend — FastAPI"]
    EVR["events.py"]
    SUB["submissions.py"]
    RES["results.py"]
    ACC["accounts.py"]
    PADM["platform_admin.py"]
    CRYPTO["crypto.py<br/>AES-256-GCM · Argon2id · HMAC-SHA256"]
    DB[("SQLite<br/>via aiosqlite, WAL")]
  end

  IDX -->|"POST /events"| EVR
  EVT -->|"GET /events/{id}"| EVR
  ADM -->|"GET /events/{id}/admin<br/>PUT /events/{id}<br/>POST /events/{id}/archive · /unarchive<br/>POST /events/{id}/copy"| EVR
  EVT -->|"POST · PUT · DELETE /events/{id}/submissions<br/>GET /events/{id}/submissions/me"| SUB
  EVT -->|"GET /events/{id}/results"| RES
  EVT -->|"POST /accounts/check-username<br/>POST /accounts · POST /accounts/session"| ACC
  ME -->|"GET · PATCH · DELETE /accounts/me<br/>GET /accounts/me/events<br/>POST /accounts/recovery(/confirm)<br/>DELETE /accounts/session(s)"| ACC
  PA -->|"GET /platform-admin/events (incl. title/description)<br/>POST /platform-admin/events/{id}/delete · /restore<br/>POST /platform-admin/users/reset-passphrase · /delete"| PADM

  EVR --> CRYPTO
  SUB --> CRYPTO
  ACC --> CRYPTO
  PADM --> CRYPTO
  PADM --> DB
  CRYPTO --> DB
  RES --> DB
```

---

## Table of Contents

- [GameTime](#gametime)
  - [Features](#features)
  - [Architecture](#architecture)
  - [Table of Contents](#table-of-contents)
  - [Capabilities](#capabilities)
    - [Respondent — anyone with the share link, no account](#respondent--anyone-with-the-share-link-no-account)
    - [Account holder](#account-holder)
    - [Event admin — holder of the event's admin token](#event-admin--holder-of-the-events-admin-token)
    - [Platform admin — an account flagged `is_admin`, moderation only](#platform-admin--an-account-flagged-is_admin-moderation-only)
    - [Cross-cutting invariants](#cross-cutting-invariants)
    - [Open questions](#open-questions)
  - [Quick Start](#quick-start)
    - [Local development](#local-development)
    - [Docker (recommended for production)](#docker-recommended-for-production)
  - [Usage](#usage)
    - [Creating an Event](#creating-an-event)
    - [Submitting Availability](#submitting-availability)
    - [Viewing Results](#viewing-results)
    - [Persistent Accounts](#persistent-accounts)
  - [Administration](#administration)
    - [Event Admin](#event-admin)
    - [Platform Admin](#platform-admin)
    - [Deployment](#deployment)
      - [Synology Container Manager](#synology-container-manager)
      - [Other platforms](#other-platforms)
    - [Configuration Reference](#configuration-reference)
  - [Maintenance](#maintenance)
    - [Updating](#updating)
    - [Backups](#backups)
    - [Running Tests](#running-tests)
    - [Database](#database)
  - [Contributing](#contributing)
    - [Development setup](#development-setup)
    - [Guidelines](#guidelines)
    - [Branch and PR conventions](#branch-and-pr-conventions)
    - [Reporting security issues](#reporting-security-issues)
  - [License](#license)

---

## Capabilities

The functional contract, by actor. Each capability has an ID so it can be referred
to directly in issues and PRs. Status is what the test suite currently enforces:
**Done** = implemented and covered by tests, **WIP** = partially implemented,
**Open** = undecided, see [Open questions](#open-questions).

### Respondent — anyone with the share link, no account

| ID | Capability | Status |
|---|---|---|
| R1 | View an event's title, description, timezone, date window and daily hours | Done |
| R2 | Mark availability **Yes** / **Maybe** per 30-minute slot; anything unmarked counts as unavailable | Done |
| R3 | Amend or withdraw the response later: the browser remembers an edit token | Done |
| R4 | View aggregate results: yes / maybe / can't counts per slot, listed by most open | Done |
| R5 | In a **named** event, see who answered and who can make each time. In an **anonymous** event, never see another respondent's name or individual answers, except the creator's own answer when they choose to answer as GM (E10) | Done |
| R8 | Be told before answering whether the event is named or anonymous | Done |
| R6 | Be blocked from using a name registered to an account without signing in | Done |
| R7 | Be refused submissions outside the event's current window or daily hours | Done |

### Account holder

| ID | Capability | Status |
|---|---|---|
| A1 | Hold **exactly one** username at a time, globally reserved, so no one else may use it in any event | Done |
| A2 | Register inline while responding to an event | Done |
| A3 | List every event participated in | Done |
| A4 | Edit past responses without keeping an edit token | Done |
| A5 | Change email or passphrase; changing the passphrase revokes other sessions | Done |
| A6 | Delete the account, detaching past responses while preserving aggregate counts | Done |
| A7 | Recover a lost passphrase via an emailed magic link valid for 15 minutes | Done |
| A8 | Change the username. The previous name is **released immediately** and becomes available to anyone else — an account never reserves more than one name at a time | Not started |

### Event admin — holder of the event's admin token

| ID | Capability | Status |
|---|---|---|
| E1 | Choose at creation whether the event is **named** (default) or **anonymous**. The choice is fixed, because people answer under it; copies keep it. Events created before the choice existed are anonymous | Done |
| E2 | Edit the title, description and timezone | Done |
| E3 | Resize the window — extend **or** contract, in either direction, for both dates and daily hours | Done |
| E4 | Answers falling outside the new bounds are **hidden, never deleted**; re-expanding the window restores them | Done |
| E5 | While hidden, an answer is **frozen** — a respondent editing during a contraction replaces only slots visible to them, and cannot alter or clear hidden ones | Done |
| E6 | Archive an event: respondents get `410 Gone`, the admin keeps access, all responses retained | WIP |
| E7 | Unarchive an event, bringing responses back intact | WIP |
| E8 | Copy an event's settings into a fresh event with its own tokens and no responses | Done |
| E9 | **Cannot** destroy an event's data permanently — that is reserved to the platform admin | Done |
| E10 | Answer as **GM**, opt-in: only the creator's browser (which remembers the admin token) sees "I'm the GM". If ticked, every result slot shows "GM can / maybe / can't". Nobody else's answers are ever shown | Done |

### Platform admin — an account flagged `is_admin`, moderation only

| ID | Capability | Status |
|---|---|---|
| P1 | List all events **including their titles and descriptions**, so that content can be moderated | Done |
| P1a | Search/filter that listing by title, description or event id | Done |
| P2 | Archive / unarchive any event | WIP |
| P3 | **Permanently delete** an event and all of its responses, unrecoverably | Not started |
| P4 | Reset any user's passphrase by username, revoking their sessions | Done |
| P5 | Delete any user's account by username | Done |
| P6 | **Cannot** see who answered what in an anonymous event, read any individual response through the moderation tools, or read any user's PII | Done |

### Cross-cutting invariants

| ID | Invariant | Status |
|---|---|---|
| X1 | In an **anonymous** event, no individual response is ever exposed to any actor, at any privilege level. The one exception is consented: the creator may show **their own** answer as GM (E10). Named events show names only to people with the event link | Done |
| X7 | Names in named events are encrypted at rest; deleting an account removes its name from every named event (its answers remain as counts) | Done |
| X2 | Title, description, username and email are encrypted at rest; lookups go through HMAC | Done |
| X3 | Admin, edit and session tokens are stored only as SHA-256 hashes | Done |
| X4 | Login failure is indistinguishable between an unknown user and a wrong passphrase | Done |
| X5 | No third-party scripts or CDN calls at runtime | Done |
| X6 | Every action is available through the documented REST API | Done |

### Open questions

These are unresolved and deliberately not implemented either way.

| ID | Question |
|---|---|
| O4 | **Renaming vs. platform-admin promotion.** Login sets `is_admin=1` whenever an account's *current* username matches `PLATFORM_ADMIN_USERNAME`, and never sets it back to `0`. Adding A8 therefore creates an escalation path: the admin renames away and keeps admin, the reserved name is released, and whoever claims it next is promoted on their next login. A8 should not ship until this is resolved — by pinning admin to an account id, or by demoting on rename. |
| O5 | **Renaming vs. past responses.** `submissions.name_hmac` is derived from the name used at submission time, so a rename leaves old responses keyed to the old name. If someone else then claims that name, they collide on `UNIQUE(event_id, name_hmac)` in any event where the original holder already responded, and are refused with a 409. |

---

## Quick Start

### Local development

```bash
git clone https://github.com/jedmitten/gameti.me.git
cd gameti.me
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # edit .env — see Configuration Reference
uvicorn backend.main:app --reload --port 8000
```

Open `http://localhost:8000`.

### Docker (recommended for production)

```bash
git clone https://github.com/jedmitten/gameti.me.git
cd gameti.me
cp .env.example .env          # edit .env before first run
docker compose up -d
```

---

## Usage

### Scheduling a game, start to finish

GameTime presents options, not decisions: it lays out every slot and flags the facts, and never filters or picks. The group decides.

- **GM or organiser:** create the event (named, unless your group needs anonymity) and send the share link to your players. This browser remembers the event, so when you add your own times you can tick **I'm the GM** to show the group when you're free. Watch the results, then agree a time together.
- **Player:** open the link, enter a name, and tap Yes / Maybe on the times you could play. This browser remembers your answer: come back to the same link to change it.
- **Results:** each slot shows yes / maybe / can't and, if the creator answered as GM, the GM's answer. In a named event it also shows who: "✅ Rick, Tom · 🤔 Will · ❌ Jed".

### Creating an Event

1. Visit the home page and click **Create Event**.
2. Enter a title and optional description, and choose **Show who answered** (default) or **Keep answers anonymous**. This can't be changed later.
3. Select your **timezone** — auto-detected from your browser, editable.
4. Pick the **availability window**: start and end date using the calendar picker. Respondents can mark any day within this range.
5. Set **daily time bounds**: the earliest and latest time (in 30-minute increments) respondents may select each day (e.g. 8:00 am – 9:00 pm).
6. Submit. You receive two things:
   - **Share URL** — send this to everyone you want responses from.
   - **Admin token** — gives you access to the admin panel. This browser remembers it, but save a copy: it is not stored in recoverable form, and without it you cannot manage the event from another device.

### Submitting Availability

1. Open the share URL.
2. Enter a display name. If the name is already registered to a persistent account, you will be asked to sign in or choose a different name.
3. Optionally check **"Save this name for future events"** and provide an email + passphrase to create a persistent account inline.
4. The calendar shows every month in the event window. Click days to select them (click again to deselect; click and drag to select a range).
5. For each selected day, a time strip appears in 30-minute slots. Click a slot to cycle through: **unset → Yes → Maybe → unset**, or click-drag across slots to paint a range at once. Use the **All Yes / All Maybe / Clear** buttons to mark an entire day at once. Slots left unset count as unavailable.
6. Submit. Without an account, this browser remembers your answer: open the same link again to change or withdraw it. Account holders can return from any device via **My Account**.

### Viewing Results

The **See Results** tab is visible to anyone with the share URL.

- A **heat-map calendar** colors each day by overall availability (`yes × 2 + maybe`).
- Click any day to see the **time breakdown** — yes / maybe / can't counts per 30-minute slot, and the GM's answer if the creator answered as GM.
- **Most open times** lists the slots with the most people free. Nothing is hidden or ranked away.
- The results page refreshes automatically every 30 seconds.

In a **named** event the page also lists who has answered and, for each time, who can make it. In an **anonymous** event no names are shown at any point; the page shows only aggregate counts.

### Persistent Accounts

Creating an account is optional and never required to respond to an event.

Benefits:
- Your username is reserved globally — no one else can use it in any event, even ephemerally.
- You can find all events you have participated in at **My Account → My Events**.
- You can edit past responses without saving an edit token.
- You can change your email or passphrase at any time, or delete your account entirely (`PATCH` / `DELETE /accounts/me`). Deleting an account detaches your past responses — their aggregate counts are preserved, but they are no longer linked to you.

**Register** at `/me`, or inline when submitting to an event.  
**Recover a lost passphrase** via the "Forgot passphrase?" link — a magic link is sent to your registered email, valid for 15 minutes.

---

## Administration

### Event Admin

Each event has one admin, identified by the admin token issued at creation.

Access the admin panel at `/admin/{event_id}` — paste your admin token when prompted, or append it as `?key={token}` to auto-fill.

The admin panel (all actions authenticated with the admin token) supports:
- Total number of respondents, and whether the event is named or anonymous (the admin panel never lists answers; in a named event they're on the public results)
- Event window
- A link to the public results view
- **Edit Event** (`PUT /events/{id}`) — change the title, description, timezone, date window, or daily time bounds. The window may be extended or contracted in either direction at any time. Responses that fall outside the new bounds are hidden from results rather than deleted, so re-expanding the window brings the original answers back. While an answer is hidden it is also frozen: a respondent editing their response during a contraction replaces only the slots currently visible to them, and cannot alter or clear the hidden ones.
- **Archive Event** (`POST /events/{id}/archive`) — a **recoverable** soft delete. The event immediately disappears for respondents (public pages return `410 Gone`) but its data is retained.
- **Unarchive Event** (`POST /events/{id}/unarchive`) — responses come back intact, at any time. (The older `DELETE /events/{id}` and `POST /events/{id}/restore` routes still work.)
- **Copy Event** (`POST /events/{id}/copy`) — duplicate an event's settings into a brand-new event with its own share URL and admin token and no responses.

There is no way to recover a lost admin token. If lost, the event continues to work for respondents but cannot be managed by the creator. Events do not expire.

### Platform Admin

> **Terminology:** *site admin* and *platform admin* are synonyms — a single instance-wide administrative role. The separate shared-secret site admin, and its `SITE_ADMIN_SECRET` environment variable, have been removed; use the platform admin for everything it did.

An optional **platform admin** is a real user account with an elevated role, used for moderation across the whole instance. It provides a dashboard at **`/platform-admin`**.

**Bootstrap:** set `PLATFORM_ADMIN_USERNAME` to the username you want promoted, register that username at `/me` (or log in if it already exists), and it is flagged as admin at registration or on the next login. Leave the variable empty to disable the platform admin entirely.

**Scope — moderation only, and anonymity is preserved:**
- **Events:** list all events — titles and descriptions are decrypted so that abusive content can actually be identified, alongside dates, respondent counts and archived status — and **archive / unarchive** any event. Search filters the 200 most recent events. Individual responses are **never** exposed; only aggregate respondent counts.
- **Users:** **reset a passphrase** or **delete an account**, acting by username (no browsing of other users' emails or PII).

The moderation tools **never show who answered what**: in anonymous events the guarantee holds even here, and named events show names only on their own public results page. Event *content* is visible because moderation requires it, but respondent *answers* are not. It also cannot edit event content or read user PII; those were deliberately left out of scope. All actions authenticate with the admin's elevated **session token** (`X-Session-Token`), not a shared secret.

```bash
# Example: delete an event by ID (session token from logging in as the admin account)
curl -X POST https://yoursite.example.com/api/platform-admin/events/{event_id}/delete \
  -H "X-Session-Token: YOUR_ADMIN_SESSION_TOKEN"
```

### Deployment

#### Synology Container Manager

1. Clone the repo to your Synology (via SSH or File Station).
2. Copy and fill in the environment file:
   ```bash
   cp .env.example .env
   nano .env
   ```
3. Start the container:
   ```bash
   docker compose up -d
   ```
4. In **Synology Control Panel → Application Portal → Reverse Proxy**, create a rule:
   - Source: `https://yoursite.example.com` (HTTPS, port 443)
   - Destination: `http://localhost:8000`
   - Enable **Let's Encrypt** for automatic TLS.

#### Other platforms

The app ships as a standard Docker image and runs anywhere Docker runs. Platforms known to work with no code changes:

- **Fly.io** — `fly launch` from the repo root; add a persistent volume at `/app/data`.
- **Railway** — connect the repo; set env vars in the dashboard; add a volume for `/app/data`.
- Any Linux VPS running Docker.

SQLite is suitable for the intended use case (small groups, low concurrency). For higher traffic, the data layer can be migrated to PostgreSQL by swapping `aiosqlite` for `asyncpg` and adjusting the schema — the application logic does not change.

### Configuration Reference

All configuration is via environment variables (or a `.env` file in the project root).

| Variable | Required | Default | Description |
|---|---|---|---|
| `SECRET_KEY` | Yes | — | 64-character hex string. Used as HKDF master key for AES encryption and HMAC lookups. Generate with `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `PLATFORM_ADMIN_USERNAME` | No | _(empty)_ | Username promoted to platform admin (moderation dashboard at `/platform-admin`). Register/log in as this user to activate. Empty disables it. |
| `BASE_URL` | Yes | `http://localhost:8000` | Public-facing URL with no trailing slash. Used in recovery email links. |
| `DB_PATH` | No | `data/gametime.db` | Path to SQLite database file. The directory is created automatically. |
| `SMTP_HOST` | No | _(empty)_ | SMTP server hostname. Leave empty to disable email; recovery tokens print to stdout instead. |
| `SMTP_PORT` | No | `587` | SMTP port. |
| `SMTP_USER` | No | _(empty)_ | SMTP username. |
| `SMTP_PASSWORD` | No | _(empty)_ | SMTP password. |
| `SMTP_FROM` | No | `noreply@localhost` | From address for recovery emails. |
| `SMTP_TLS` | No | `true` | Use STARTTLS for SMTP. |

> **Rotating `SECRET_KEY`** invalidates all encrypted fields in the database (event titles, descriptions, user emails, usernames). Do not rotate without a migration plan. Admin tokens, edit tokens, and session tokens are stored as SHA-256 hashes and are unaffected by key rotation.

---

## Maintenance

### Updating

```bash
git pull
docker compose up -d --build   # rebuilds the image with new code
```

The database schema uses `CREATE TABLE IF NOT EXISTS` — schema additions are safe to run on startup without data loss. Breaking schema changes will be noted in the changelog.

### Backups

The entire application state lives in a single SQLite file. Back it up by copying `data/gametime.db` while the app is idle, or use SQLite's online backup:

```bash
sqlite3 data/gametime.db ".backup data/gametime.backup.db"
```

For scheduled backups on Synology, use Task Scheduler to run the above command and copy the output to a backup share. The database is typically small (a few MB for typical usage).

To restore, stop the container, replace `data/gametime.db` with your backup, and restart.

### Running Tests

```bash
python -m pytest tests/ -v
```

The suite covers all API endpoints, CRUD flows, privacy invariants, end-to-end scenarios, and the Discord bot (with Discord and Claude faked). Tests run against a throwaway SQLite file in a temporary directory and do not touch the production database.

Run tests before deploying any local changes:

```bash
python -m pytest tests/ -q && docker compose up -d --build
```

Bot extraction quality is measured separately against a real, private transcript: `python -m evals.bot_extraction --runs 3` (needs `ANTHROPIC_API_KEY` and the gitignored `data/eval/` files; each run is a paid model call).

### Database

The app uses SQLite in WAL mode. Direct inspection:

```bash
sqlite3 data/gametime.db
```

Useful queries:

```sql
-- Active events
SELECT id, window_start, window_end, deleted_at FROM events ORDER BY created_at DESC;

-- Respondent counts per event
SELECT event_id, COUNT(*) as respondents FROM submissions GROUP BY event_id;

```

Note: event titles, descriptions, and usernames are AES-256-GCM encrypted in the database. They are not readable via direct SQL queries without the `SECRET_KEY`.

---

## Contributing

Contributions are welcome. Please open an issue before starting significant work so we can discuss the approach.

### Development setup

See [Local development](#local-development).

### Guidelines

- **Run the test suite before opening a PR.** All tests must pass: `python -m pytest tests/ -q`
- **Add tests for new API behaviour.** Aim to cover happy paths, error paths, and any privacy/security invariants.
- **Privacy properties are non-negotiable.** In anonymous events, do not add features that expose individual respondent data to event admins or other participants; named events show names only because the creator chose that and respondents were told before answering. Any change that touches auth, encryption, or anonymity requires extra scrutiny.
- **Keep the frontend dependency-free.** No new external scripts or CDN calls. If a JS library is needed, vendor it under `frontend/static/`.
- **Follow existing code style.** The backend uses standard FastAPI/Pydantic patterns; the frontend uses Alpine.js components with no build step.
- **No AI-generated commit messages** that reference the tool used to write them.

### Branch and PR conventions

- Branch from `main`.
- Use `type/short-description` naming: `feat/results-export`, `fix/timezone-edge-case`, `docs/deployment-guide`.
- PR titles should be imperative and specific: `Add CSV export for results` not `Updates`.
- One logical change per PR.

### Reporting security issues

Please do not open a public GitHub issue for security vulnerabilities. Email the maintainer directly (see GitHub profile). Include a description of the issue, steps to reproduce, and your assessment of impact. You will receive a response within 48 hours.

---

## License

[MIT](LICENSE) — see the LICENSE file for full text.

---

## Discord bot (group mode)

`bot/` is a Discord bot for a known group, like a tabletop campaign. It reads a
scheduling channel, uses Claude to work out each person's Yes / Maybe / No per
proposed date, and posts the grid as an image with an outlook that lists every
upcoming date with its facts: who's in, who's out, who hasn't answered, and who
it's waiting on.

**Tell the group first.** The bot sends the channel's recent messages to
Anthropic's Claude API. `/gametime watch` says so publicly in the channel, but
get the group's OK before you run it. The model call sits behind one class
(`ClaudeExtractor` in `bot/extract.py`), so a local model can replace it later.

This is **not anonymous**. The grid shows names, and it is posted only back into
the channel whose members wrote the messages. Its data lives in its own
`data/bot.sqlite`, apart from the web app's anonymous events.

| Command | What it does |
|---|---|
| `/gametime watch` | Turns the bot on for this channel and says so publicly. About 20s after the chat goes quiet, it reacts 📅 to each message that gave someone's availability and updates a pinned grid. The grid's **My answers** button shows "<you> are available …" with everything known about you for this session. |
| `/gametime next [private]` | The next session now: outlook text, the calendar image, and a date picker. Picking a date shows everyone's answer and notes, with Yes / Maybe / Can't buttons to set your own. |
| `/gametime set <day> <yes/maybe/no> [note]` | Your own answer. It beats anything the chat says until you say something newer in the chat. |
| `/gametime role <member> <GM/Player/None>` | Registers who runs and who plays this channel's game. Each channel has its own roster, so one server can run several campaigns. |
| `/gametime rules [gms_needed] [max_absent]` | When a date works: **All GMs** (default) or **Any one GM** for co-GMs, and how many players can miss (default 1). |
| `/gametime roster` | Shows the GMs, players and rules. |
| `/gametime clear <day>` / `/gametime unwatch` | Undo either one. |

**Players need no commands.** They just talk in the channel. A 📅 reaction means
the bot counted their message. **My answers** on the pinned grid shows what it
heard, and the date picker's ✅ / 🤔 / ❌ buttons fix anything it got wrong.

The bot works out which session is being scheduled from the dates in the chat.
Once a locked-in date has passed, it treats that session as played and moves on
to the next round of scheduling.

Each date is checked against the channel's rules (by default every GM is there
and at most one player is out). A date that breaks them is flagged ⚠️, never
hidden or picked: the group decides. Until a GM is registered, the bot guesses
from the chat and says so. Current GMs or anyone with Manage Channels can change the
roster and rules; before any GM is registered, anyone can.

Cells with a dashed border were inferred from someone else's message (for
example, "everyone but Will can do either day") and never confirmed by that
person. Past dates fade out.

**Setup**

1. Discord Developer Portal → New Application → **Bot**: copy the token and turn
   on **Message Content Intent**.
2. OAuth2 → URL Generator: scopes `bot` and `applications.commands`; permissions
   View Channels, Send Messages, Attach Files, Read Message History, Add
   Reactions, plus Manage Messages if you want the live grid pinned. Invite it
   to a test server first.
3. Set `DISCORD_TOKEN` and `ANTHROPIC_API_KEY` in `.env`, then
   `docker compose --profile bot up -d`, or `python -m bot.main` locally.
4. In the channel: `/gametime watch`, then `/gametime role @yourGM GM`.

| Variable | Default | Description |
|---|---|---|
| `DISCORD_TOKEN` | _(required)_ | The bot's token from the Developer Portal. |
| `ANTHROPIC_API_KEY` | _(required)_ | Claude API key used to read the chat. |
| `GAMETIME_TZ` | `America/Los_Angeles` | The group's timezone, for "today" and message times. |
| `GAMETIME_DEBOUNCE_SECONDS` | `20` | Quiet time before the grid refreshes. |
| `GAMETIME_HISTORY_LIMIT` | `300` | How many recent messages are read. |
| `GAMETIME_BOT_DB` | `data/bot.sqlite` | The bot's own database. |

Each refresh sends up to `GAMETIME_HISTORY_LIMIT` recent messages to Claude,
and only when something changed or the day rolled over. An unchanged channel
reuses the cached result.
