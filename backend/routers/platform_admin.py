"""Platform admin (moderation) endpoints.

Authenticated with an elevated session — an account flagged is_admin, bootstrapped
via the PLATFORM_ADMIN_USERNAME env var. Scope is deliberately moderation-only and
anonymity-preserving. The platform admin can list events — including their titles and
descriptions, so that content can actually be moderated — and delete/restore events, and
can reset a user's passphrase or delete an account by username. It can NEVER see
individual responses, who answered what, or any user's PII.
"""
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from ..crypto import decrypt, hash_passphrase, hash_token, hmac_username
from ..database import get_db

router = APIRouter(tags=["platform-admin"])

_EVENT_LIST_LIMIT = 200


async def _require_admin(db, session_token: Optional[str]):
    """Resolve the session and require an is_admin account, else 401/403."""
    if not session_token:
        raise HTTPException(status_code=401, detail="Session token required")

    async with db.execute(
        "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
        (hash_token(session_token),),
    ) as cursor:
        session = await cursor.fetchone()

    if session is None:
        raise HTTPException(status_code=401, detail="Invalid session token")

    expiry = datetime.fromisoformat(session["expires_at"])
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if datetime.now(tz=timezone.utc) > expiry:
        raise HTTPException(status_code=401, detail="Session expired")

    async with db.execute(
        "SELECT id, is_admin FROM accounts WHERE id = ?", (session["account_id"],)
    ) as cursor:
        account = await cursor.fetchone()

    if account is None:
        raise HTTPException(status_code=401, detail="Account not found")
    if not account["is_admin"]:
        raise HTTPException(status_code=403, detail="Platform admin privileges required")

    return account


class ResetPassphraseRequest(BaseModel):
    username: str
    new_passphrase: str


class DeleteUserRequest(BaseModel):
    username: str


@router.get("/platform-admin/status")
async def admin_status(
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    """Lightweight check the dashboard uses to decide whether to show itself."""
    if not x_session_token:
        return {"is_admin": False}
    async with get_db() as db:
        async with db.execute(
            "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
            (hash_token(x_session_token),),
        ) as cursor:
            session = await cursor.fetchone()
        if session is None:
            return {"is_admin": False}
        async with db.execute(
            "SELECT is_admin FROM accounts WHERE id = ?", (session["account_id"],)
        ) as cursor:
            account = await cursor.fetchone()
    return {"is_admin": bool(account and account["is_admin"])}


@router.get("/platform-admin/events")
async def list_events(
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    """List events with their content, for moderation.

    Titles and descriptions are decrypted here so abusive content can be identified.
    Individual responses are never exposed — only aggregate respondent counts.
    """
    async with get_db() as db:
        await _require_admin(db, x_session_token)

        async with db.execute(
            """
            SELECT e.id, e.title_enc, e.description_enc, e.timezone,
                   e.window_start, e.window_end,
                   e.created_at, e.deleted_at,
                   (SELECT COUNT(*) FROM submissions s WHERE s.event_id = e.id) AS respondent_count
            FROM events e
            ORDER BY e.created_at DESC
            LIMIT ?
            """,
            (_EVENT_LIST_LIMIT,),
        ) as cursor:
            rows = await cursor.fetchall()

    return {
        "events": [
            {
                "id": r["id"],
                "title": decrypt(r["title_enc"]),
                "description": decrypt(r["description_enc"]) if r["description_enc"] else None,
                "timezone": r["timezone"],
                "window_start": r["window_start"],
                "window_end": r["window_end"],
                "created_at": r["created_at"],
                "deleted": r["deleted_at"] is not None,
                "respondent_count": r["respondent_count"],
            }
            for r in rows
        ]
    }


@router.post("/platform-admin/events/{event_id}/delete", status_code=200)
async def delete_event(
    event_id: str,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    async with get_db() as db:
        await _require_admin(db, x_session_token)
        async with db.execute("SELECT deleted_at FROM events WHERE id = ?", (event_id,)) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Event not found")
        now = datetime.now(tz=timezone.utc).isoformat()
        await db.execute("UPDATE events SET deleted_at=? WHERE id=?", (now, event_id))
        await db.commit()
    return {"id": event_id, "deleted": True}


@router.post("/platform-admin/events/{event_id}/restore", status_code=200)
async def restore_event(
    event_id: str,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    async with get_db() as db:
        await _require_admin(db, x_session_token)
        async with db.execute("SELECT deleted_at FROM events WHERE id = ?", (event_id,)) as cursor:
            row = await cursor.fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Event not found")
        await db.execute("UPDATE events SET deleted_at=NULL WHERE id=?", (event_id,))
        await db.commit()
    return {"id": event_id, "deleted": False}


@router.post("/platform-admin/users/reset-passphrase", status_code=200)
async def reset_passphrase(
    body: ResetPassphraseRequest,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    if len(body.new_passphrase) < 8:
        raise HTTPException(status_code=422, detail="Passphrase must be at least 8 characters")

    async with get_db() as db:
        await _require_admin(db, x_session_token)

        username_hmac = hmac_username(body.username.strip())
        async with db.execute(
            "SELECT id FROM accounts WHERE username_hmac = ?", (username_hmac,)
        ) as cursor:
            account = await cursor.fetchone()
        if account is None:
            raise HTTPException(status_code=404, detail="Account not found")

        new_hash = await run_in_threadpool(hash_passphrase, body.new_passphrase)
        await db.execute(
            "UPDATE accounts SET passphrase_hash=?, recovery_token_hash=NULL, recovery_token_expires=NULL WHERE id=?",
            (new_hash, account["id"]),
        )
        # Invalidate all sessions for that account
        await db.execute("DELETE FROM account_sessions WHERE account_id=?", (account["id"],))
        await db.commit()

    return {"message": "Passphrase reset; all sessions revoked"}


@router.post("/platform-admin/users/delete", status_code=200)
async def delete_user(
    body: DeleteUserRequest,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    async with get_db() as db:
        admin = await _require_admin(db, x_session_token)

        username_hmac = hmac_username(body.username.strip())
        async with db.execute(
            "SELECT id FROM accounts WHERE username_hmac = ?", (username_hmac,)
        ) as cursor:
            account = await cursor.fetchone()
        if account is None:
            raise HTTPException(status_code=404, detail="Account not found")
        if account["id"] == admin["id"]:
            raise HTTPException(status_code=409, detail="Refusing to delete your own admin account")

        await db.execute("DELETE FROM accounts WHERE id=?", (account["id"],))
        await db.commit()

    return {"message": "Account deleted"}
