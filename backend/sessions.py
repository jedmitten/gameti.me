"""Account sessions: the one place a session token is issued or resolved."""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from .crypto import generate_token, hash_token

SESSION_LIFETIME_DAYS = 7


async def create_session(db, account_id: str) -> str:
    """Issue a new session for the account and return its token."""
    token = generate_token()
    now = datetime.now(tz=timezone.utc)
    await db.execute(
        "INSERT INTO account_sessions (token_hash, account_id, created_at, expires_at) "
        "VALUES (?, ?, ?, ?)",
        (hash_token(token), account_id, now.isoformat(),
         (now + timedelta(days=SESSION_LIFETIME_DAYS)).isoformat()),
    )
    return token


async def get_session_account(token: str, db):
    """The account behind a live session token, else 401."""
    async with db.execute(
        "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
        (hash_token(token),),
    ) as cursor:
        session = await cursor.fetchone()

    if session is None:
        raise HTTPException(status_code=401, detail="Invalid or expired session token")

    expiry = datetime.fromisoformat(session["expires_at"])
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if datetime.now(tz=timezone.utc) > expiry:
        raise HTTPException(status_code=401, detail="Session expired")

    async with db.execute(
        "SELECT * FROM accounts WHERE id = ?", (session["account_id"],)
    ) as cursor:
        account = await cursor.fetchone()

    if account is None:
        raise HTTPException(status_code=401, detail="Account not found")
    return account
