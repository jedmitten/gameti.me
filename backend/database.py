import os
from contextlib import asynccontextmanager

import aiosqlite

from .config import settings
from .slots import local_to_utc


@asynccontextmanager
async def get_db():
    db_path = settings.db_path
    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("PRAGMA foreign_keys=ON")
        yield db


async def load_open_event(db, event_id: str):
    """The event, for public and participant access: 404 if it never existed,
    410 if it was archived."""
    from fastapi import HTTPException

    async with db.execute("SELECT * FROM events WHERE id = ?", (event_id,)) as cursor:
        event = await cursor.fetchone()
    if event is None:
        raise HTTPException(status_code=404, detail="Event not found")
    if event["deleted_at"] is not None:
        raise HTTPException(status_code=410, detail="Event has been deleted")
    return event


_AVAILABILITY_UTC_KEY = "availability_stored_as_utc"


async def _migrate_availability_to_utc(db) -> None:
    """Convert pre-existing availability from event-local slots to UTC.

    Rows written before this change meant "this half hour in the event's own
    timezone". They are rewritten as the equivalent UTC slot, using each event's
    declared zone and the row's own date, so daylight saving is applied correctly
    per row rather than as a single per-zone offset.

    Runs once, guarded by schema_meta: converting twice would shift every mark by
    a second offset. Rows are deleted and re-inserted rather than updated in place
    because (submission_id, avail_date, slot) is the primary key and a conversion
    can move a row onto a neighbouring date.
    """
    async with db.execute(
        "SELECT value FROM schema_meta WHERE key = ?", (_AVAILABILITY_UTC_KEY,)
    ) as cursor:
        if await cursor.fetchone() is not None:
            return

    async with db.execute(
        """
        SELECT a.rowid, a.submission_id, a.avail_date, a.slot, a.status, e.timezone
        FROM availability a
        JOIN submissions s ON s.id = a.submission_id
        JOIN events e ON e.id = s.event_id
        """
    ) as cursor:
        rows = await cursor.fetchall()

    converted = []
    for row in rows:
        try:
            utc_date, utc_slot = local_to_utc(row["avail_date"], row["slot"], row["timezone"])
        except Exception:
            # An event carrying an unrecognised timezone predates timezone validation.
            # Treat its marks as already-UTC rather than dropping someone's response.
            utc_date, utc_slot = row["avail_date"], row["slot"]
        converted.append((row["submission_id"], utc_date, utc_slot, row["status"]))

    if converted:
        await db.execute(
            "DELETE FROM availability WHERE submission_id IN "
            "(SELECT id FROM submissions)"
        )
        await db.executemany(
            "INSERT OR REPLACE INTO availability "
            "(submission_id, avail_date, slot, status) VALUES (?, ?, ?, ?)",
            converted,
        )

    await db.execute(
        "INSERT INTO schema_meta (key, value) VALUES (?, ?)",
        (_AVAILABILITY_UTC_KEY, "1"),
    )
    await db.commit()


async def init_db() -> None:
    db_path = settings.db_path
    os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)

    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row

        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA foreign_keys=ON")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY,
                username_hmac TEXT UNIQUE NOT NULL,
                username_enc TEXT NOT NULL,
                email_enc TEXT,
                passphrase_hash TEXT NOT NULL,
                recovery_token_hash TEXT,
                recovery_token_expires TEXT,
                created_at TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0,
                timezone TEXT NOT NULL DEFAULT 'America/Los_Angeles' 
            )
        """)

        # Migration: add is_admin to pre-existing accounts tables (platform admin)
        async with db.execute("PRAGMA table_info(accounts)") as cursor:
            account_cols = [row["name"] for row in await cursor.fetchall()]
        if "is_admin" not in account_cols:
            await db.execute("ALTER TABLE accounts ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        if "timezone" not in account_cols:
            await db.execute(
                "ALTER TABLE accounts ADD COLUMN timezone TEXT NOT NULL "
                "DEFAULT 'America/Los_Angeles'"
            )

        await db.execute("""
            CREATE TABLE IF NOT EXISTS account_sessions (
                token_hash TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id TEXT PRIMARY KEY,
                title_enc TEXT NOT NULL,
                description_enc TEXT,
                timezone TEXT NOT NULL,
                window_start TEXT NOT NULL,
                window_end TEXT NOT NULL,
                day_start_slot INTEGER NOT NULL,
                day_end_slot INTEGER NOT NULL,
                admin_token_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                deleted_at TEXT
            )
        """)

        # Migration: add deleted_at to pre-existing events tables (soft delete)
        async with db.execute("PRAGMA table_info(events)") as cursor:
            columns = [row["name"] for row in await cursor.fetchall()]
        if "deleted_at" not in columns:
            await db.execute("ALTER TABLE events ADD COLUMN deleted_at TEXT")
        # The event creator's own submission, when they answered as the GM. Only
        # that one person's availability is ever shown individually, by their choice.
        if "gm_submission_id" not in columns:
            await db.execute("ALTER TABLE events ADD COLUMN gm_submission_id TEXT")
        # Named (1) or anonymous (0). Events from before this column existed were
        # created under the "never shown" promise, so they migrate as anonymous;
        # new events choose, and default to named.
        if "show_names" not in columns:
            await db.execute(
                "ALTER TABLE events ADD COLUMN show_names INTEGER NOT NULL DEFAULT 0")

        # Migration: events no longer expire — drop the vestigial column if present
        if "expires_at" in columns:
            await db.execute("ALTER TABLE events DROP COLUMN expires_at")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS submissions (
                id TEXT PRIMARY KEY,
                event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
                account_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
                name_hmac TEXT NOT NULL,
                edit_token_hash TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(event_id, name_hmac)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS availability (
                submission_id TEXT NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
                -- avail_date and slot are UTC. Clients submit and read the event's own
                -- local grid; backend.slots converts at the boundary. Storing UTC keeps
                -- a mark unambiguous no matter which zone anyone views it from.
                avail_date TEXT NOT NULL,
                slot INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('yes','maybe')),
                PRIMARY KEY (submission_id, avail_date, slot)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # A respondent's name, encrypted, kept only in named events.
        async with db.execute("PRAGMA table_info(submissions)") as cursor:
            if "name_enc" not in [row["name"] for row in await cursor.fetchall()]:
                await db.execute("ALTER TABLE submissions ADD COLUMN name_enc TEXT")

        # Deleting an account removes its name from named events; the answers stay
        # as anonymous counts, the same as in anonymous events.
        await db.execute("""
            CREATE TRIGGER IF NOT EXISTS forget_deleted_account_names
            BEFORE DELETE ON accounts
            BEGIN
                UPDATE submissions SET name_enc = NULL WHERE account_id = OLD.id;
            END
        """)

        await _migrate_availability_to_utc(db)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_sub_event ON submissions(event_id)
        """)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_avail_sub ON availability(submission_id)
        """)

        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessions_acct ON account_sessions(account_id)
        """)

        await db.commit()
