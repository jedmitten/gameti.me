"""Small SQLite store for the bot: watched channels, the live status message,
explicit overrides, and the last good extraction per channel.

Separate from the web app's database on purpose: group-mode data holds names,
the web app's anonymous events never do.
"""
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from bot.models import Extraction, Override, Roster

SCHEMA = """
CREATE TABLE IF NOT EXISTS watch (
    channel_id        TEXT PRIMARY KEY,
    guild_id          TEXT NOT NULL,
    status_message_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS override (
    channel_id TEXT NOT NULL,
    user_id    TEXT NOT NULL,     -- Discord user id, so nickname changes don't orphan it
    person     TEXT NOT NULL,     -- display name when it was set
    date       TEXT NOT NULL,
    status     TEXT NOT NULL CHECK (status IN ('yes','maybe','no')),
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (channel_id, user_id, date)
);
CREATE TABLE IF NOT EXISTS role (
    channel_id TEXT NOT NULL,     -- one campaign per channel; a server can have several
    user_id    TEXT NOT NULL,
    name       TEXT NOT NULL,     -- display name when registered
    role       TEXT NOT NULL CHECK (role IN ('gm','player')),
    PRIMARY KEY (channel_id, user_id)
);
CREATE TABLE IF NOT EXISTS rules (
    channel_id TEXT PRIMARY KEY,
    gms_needed TEXT NOT NULL DEFAULT 'all' CHECK (gms_needed IN ('all','any')),
    max_absent INTEGER NOT NULL DEFAULT 1 CHECK (max_absent >= 0)
);
CREATE TABLE IF NOT EXISTS extraction (
    channel_id      TEXT PRIMARY KEY,
    last_message_id TEXT NOT NULL,
    payload         TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    # ── watched channels ──────────────────────────────────────────────────
    def watch(self, guild_id: str, channel_id: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO watch (channel_id, guild_id) VALUES (?, ?)",
            (channel_id, guild_id),
        )
        self.db.commit()

    def unwatch(self, channel_id: str) -> None:
        self.db.execute("DELETE FROM watch WHERE channel_id = ?", (channel_id,))
        self.db.commit()

    def watched(self) -> dict[str, str]:
        """channel_id -> status_message_id ('' if not posted yet)."""
        return dict(self.db.execute("SELECT channel_id, status_message_id FROM watch"))

    def set_status_message(self, channel_id: str, message_id: str) -> None:
        self.db.execute("UPDATE watch SET status_message_id = ? WHERE channel_id = ?",
                        (message_id, channel_id))
        self.db.commit()

    # ── explicit answers ──────────────────────────────────────────────────
    def set_override(self, channel_id: str, o: Override) -> None:
        self.db.execute(
            "INSERT INTO override (channel_id, user_id, person, date, status, note, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (channel_id, user_id, date) DO UPDATE "
            "SET person = excluded.person, status = excluded.status, note = excluded.note, "
            "updated_at = excluded.updated_at",
            (channel_id, o.user_id or o.person, o.person, o.date, o.status, o.note,
             o.at or _now()),
        )
        self.db.commit()

    def clear_override(self, channel_id: str, user_id: str, date: str) -> None:
        self.db.execute("DELETE FROM override WHERE channel_id = ? AND user_id = ? AND date = ?",
                        (channel_id, user_id, date))
        self.db.commit()

    def overrides(self, channel_id: str) -> list[Override]:
        rows = self.db.execute(
            "SELECT person, date, status, note, user_id, updated_at FROM override "
            "WHERE channel_id = ?", (channel_id,),
        )
        return [Override(*row) for row in rows]

    # ── roster: GMs, players, rules ───────────────────────────────────────
    def set_role(self, channel_id: str, user_id: str, name: str, role: str | None) -> None:
        """role: 'gm', 'player', or None to take them off the roster."""
        if role is None:
            self.db.execute("DELETE FROM role WHERE channel_id = ? AND user_id = ?",
                            (channel_id, user_id))
        else:
            self.db.execute(
                "INSERT INTO role (channel_id, user_id, name, role) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (channel_id, user_id) DO UPDATE SET name = excluded.name, "
                "role = excluded.role", (channel_id, user_id, name, role))
        self.db.commit()

    def roles(self, channel_id: str) -> list[tuple[str, str, str]]:
        """(user_id, name, role) in the order they were registered."""
        return list(self.db.execute(
            "SELECT user_id, name, role FROM role WHERE channel_id = ? ORDER BY rowid",
            (channel_id,)))

    def set_rules(self, channel_id: str, gms_needed: str | None = None,
                  max_absent: int | None = None) -> None:
        self.db.execute("INSERT OR IGNORE INTO rules (channel_id) VALUES (?)", (channel_id,))
        if gms_needed is not None:
            self.db.execute("UPDATE rules SET gms_needed = ? WHERE channel_id = ?",
                            (gms_needed, channel_id))
        if max_absent is not None:
            self.db.execute("UPDATE rules SET max_absent = ? WHERE channel_id = ?",
                            (max_absent, channel_id))
        self.db.commit()

    def roster(self, channel_id: str, names: dict[str, str] | None = None) -> Roster:
        """The channel's roster, with each person's current display name when
        `names` (user id -> name) has it."""
        names = names or {}
        gms, players = [], []
        for user_id, name, role in self.roles(channel_id):
            (gms if role == "gm" else players).append(names.get(user_id, name))
        row = self.db.execute("SELECT gms_needed, max_absent FROM rules WHERE channel_id = ?",
                              (channel_id,)).fetchone()
        gms_needed, max_absent = row or ("all", 1)
        return Roster(tuple(gms), tuple(players), gms_needed, max_absent)

    # ── cached extraction ─────────────────────────────────────────────────
    def save_extraction(self, channel_id: str, last_message_id: str, ext: Extraction) -> None:
        self.db.execute(
            "INSERT INTO extraction (channel_id, last_message_id, payload, updated_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (channel_id) DO UPDATE SET "
            "last_message_id = excluded.last_message_id, payload = excluded.payload, "
            "updated_at = excluded.updated_at",
            (channel_id, last_message_id, ext.model_dump_json(), _now()),
        )
        self.db.commit()

    def extraction(self, channel_id: str) -> tuple[str, Extraction] | None:
        row = self.db.execute(
            "SELECT last_message_id, payload FROM extraction WHERE channel_id = ?",
            (channel_id,),
        ).fetchone()
        if not row:
            return None
        return row[0], Extraction.model_validate_json(row[1])
