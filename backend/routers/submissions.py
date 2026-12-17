from datetime import datetime, timezone
from typing import Optional
import uuid

from fastapi import APIRouter, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..crypto import (
    decrypt,
    encrypt,
    generate_token,
    hash_passphrase,
    hash_token,
    hmac_name_in_event,
    hmac_username,
    verify_token,
)
from ..database import get_db
from ..slots import in_event_window, local_to_utc, utc_to_local
from ..timeutil import validate_email, validate_username

router = APIRouter(tags=["submissions"])

_MAX_AVAILABILITY_ITEMS = 1000


class AvailabilityItem(BaseModel):
    date: str
    slot: int
    status: str


class SubmitRequest(BaseModel):
    model_config = {"populate_by_name": True}

    name: str
    availability: list[AvailabilityItem]
    create_account: bool = Field(default=False, alias="register")
    email: Optional[str] = None
    passphrase: Optional[str] = None
    # Only the event creator (X-Admin-Token) may set this. True: this answer is
    # the GM's and is shown next to the results. False: stop showing it.
    as_gm: Optional[bool] = None


class UpdateAvailabilityRequest(BaseModel):
    availability: list[AvailabilityItem]
    as_gm: Optional[bool] = None   # as in SubmitRequest


def _check_gm_request(as_gm: Optional[bool], admin_token: Optional[str], event) -> None:
    """Answering as GM shows that one person's availability to everyone, so only
    the event creator, holding the admin token, may opt in or out."""
    if as_gm is not None and not (admin_token and verify_token(admin_token,
                                                                event["admin_token_hash"])):
        raise HTTPException(status_code=403, detail="Only the event creator can answer as GM")


async def _apply_gm(db, event_id: str, submission_id: str, as_gm: Optional[bool]) -> None:
    if as_gm:
        await db.execute("UPDATE events SET gm_submission_id = ? WHERE id = ?",
                         (submission_id, event_id))
    elif as_gm is False:
        await db.execute(
            "UPDATE events SET gm_submission_id = NULL WHERE id = ? AND gm_submission_id = ?",
            (event_id, submission_id))


def _ensure_event_open(event_row) -> None:
    """Reject soft-deleted or expired events for participant writes."""
    if event_row["deleted_at"] is not None:
        raise HTTPException(status_code=410, detail="Event has been deleted")


def _validate_availability(items: list[AvailabilityItem], event_row) -> None:
    if len(items) > _MAX_AVAILABILITY_ITEMS:
        raise HTTPException(
            status_code=422,
            detail=f"availability may not exceed {_MAX_AVAILABILITY_ITEMS} items",
        )

    window_start = event_row["window_start"]
    window_end = event_row["window_end"]
    day_start = event_row["day_start_slot"]
    day_end = event_row["day_end_slot"]

    for item in items:
        if item.status not in ("yes", "maybe"):
            raise HTTPException(status_code=422, detail=f"Invalid status: {item.status}")
        if item.slot < 0 or item.slot > 47:
            raise HTTPException(status_code=422, detail=f"Invalid slot: {item.slot}")
        if not (window_start <= item.date <= window_end):
            raise HTTPException(
                status_code=422,
                detail=f"Date {item.date} is outside event window",
            )
        if item.slot < day_start or item.slot >= day_end:
            raise HTTPException(
                status_code=422,
                detail=f"Slot {item.slot} is outside event day hours",
            )


async def _clear_in_window(db, submission_id: str, event) -> None:
    """Delete this submission's marks that lie inside the event's current window.

    Marks outside it are preserved: an admin may have contracted the window and may
    re-expand it later, and a respondent editing today must not destroy answers they
    cannot currently see. Filtering happens in Python because the UTC value of a given
    local hour depends on the date, so it cannot be a fixed SQL predicate.
    """
    async with db.execute(
        "SELECT avail_date, slot FROM availability WHERE submission_id=?", (submission_id,)
    ) as cursor:
        rows = await cursor.fetchall()

    doomed = [
        (submission_id, r["avail_date"], r["slot"])
        for r in rows
        if in_event_window(
            r["avail_date"], r["slot"], event["timezone"],
            event["window_start"], event["window_end"],
            event["day_start_slot"], event["day_end_slot"],
        )
    ]
    if doomed:
        await db.executemany(
            "DELETE FROM availability WHERE submission_id=? AND avail_date=? AND slot=?",
            doomed,
        )


@router.post("/events/{event_id}/submissions", status_code=201)
async def create_submission(
    event_id: str,
    body: SubmitRequest,
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
):
    async with get_db() as db:
        async with db.execute("SELECT * FROM events WHERE id = ?", (event_id,)) as cursor:
            event = await cursor.fetchone()

        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")

        _ensure_event_open(event)
        _validate_availability(body.availability, event)
        _check_gm_request(body.as_gm, x_admin_token, event)

        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name must not be empty")

        account_id: Optional[str] = None
        now = datetime.now(tz=timezone.utc).isoformat()

        if x_session_token:
            token_hash = hash_token(x_session_token)
            async with db.execute(
                "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
                (token_hash,),
            ) as cursor:
                session = await cursor.fetchone()

            if session is None:
                raise HTTPException(status_code=401, detail="Invalid session token")

            session_expiry = datetime.fromisoformat(session["expires_at"])
            if session_expiry.tzinfo is None:
                session_expiry = session_expiry.replace(tzinfo=timezone.utc)
            if datetime.now(tz=timezone.utc) > session_expiry:
                raise HTTPException(status_code=401, detail="Session expired")

            account_id = session["account_id"]

        elif body.create_account and body.email and body.passphrase:
            # Inline registration — validate inputs with shared validators (P0-3)
            reg_username = validate_username(name)
            reg_email = validate_email(body.email)

            if len(body.passphrase) < 8:
                raise HTTPException(status_code=422, detail="passphrase must be at least 8 characters")

            new_username_hmac = hmac_username(reg_username)
            async with db.execute(
                "SELECT id FROM accounts WHERE username_hmac = ?", (new_username_hmac,)
            ) as cursor:
                existing = await cursor.fetchone()

            if existing:
                raise HTTPException(status_code=409, detail="Username already taken")

            new_account_id = str(uuid.uuid4())
            username_enc = encrypt(reg_username)
            email_enc = encrypt(reg_email)
            passphrase_hash = await run_in_threadpool(hash_passphrase, body.passphrase)

            await db.execute(
                """
                INSERT INTO accounts
                    (id, username_hmac, username_enc, email_enc, passphrase_hash, created_at, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (new_account_id, new_username_hmac, username_enc, email_enc, passphrase_hash, now, now),
            )
            account_id = new_account_id

        # For ephemeral path: check if name is a registered username
        if account_id is None:
            async with db.execute(
                "SELECT id FROM accounts WHERE username_hmac = ?",
                (hmac_username(name),),
            ) as cursor:
                name_account = await cursor.fetchone()

            if name_account is not None:
                raise HTTPException(
                    status_code=409,
                    detail={
                        "registered": True,
                        "message": "This name is registered. Sign in to use it or choose a different name.",
                    },
                )

        name_hmac = hmac_name_in_event(name, event_id)

        async with db.execute(
            "SELECT id, account_id, edit_token_hash FROM submissions WHERE event_id=? AND name_hmac=?",
            (event_id, name_hmac),
        ) as cursor:
            existing_sub = await cursor.fetchone()

        edit_token: Optional[str] = None
        submission_id: str

        if existing_sub is not None:
            can_edit = False
            if account_id and existing_sub["account_id"] == account_id:
                can_edit = True

            if not can_edit:
                raise HTTPException(status_code=409, detail="Name already taken in this event")

            submission_id = existing_sub["id"]

            if account_id is None:
                edit_token = generate_token()
                new_edit_token_hash = hash_token(edit_token)
            else:
                new_edit_token_hash = None

            await db.execute(
                "UPDATE submissions SET account_id=?, edit_token_hash=?, updated_at=? WHERE id=?",
                (account_id, new_edit_token_hash, now, submission_id),
            )
            # Replace only what falls inside the event's current window. Answers preserved
            # from an earlier, wider window stay untouched so a later re-expansion
            # restores them.
            await _clear_in_window(db, submission_id, event)
        else:
            submission_id = str(uuid.uuid4())

            if account_id is None:
                edit_token = generate_token()
                edit_token_hash: Optional[str] = hash_token(edit_token)
            else:
                edit_token_hash = None

            await db.execute(
                """
                INSERT INTO submissions
                    (id, event_id, account_id, name_hmac, edit_token_hash, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (submission_id, event_id, account_id, name_hmac, edit_token_hash, now, now),
            )

        # Clients submit the event's own local grid; storage is UTC.
        for item in body.availability:
            utc_date, utc_slot = local_to_utc(item.date, item.slot, event["timezone"])
            await db.execute(
                "INSERT INTO availability (submission_id, avail_date, slot, status) VALUES (?, ?, ?, ?)",
                (submission_id, utc_date, utc_slot, item.status),
            )

        await _apply_gm(db, event_id, submission_id, body.as_gm)
        await db.commit()

    return JSONResponse(
        status_code=201,
        content={"submission_id": submission_id, "edit_token": edit_token},
    )


@router.put("/events/{event_id}/submissions", status_code=200)
async def update_submission(
    event_id: str,
    body: UpdateAvailabilityRequest,
    x_edit_token: Optional[str] = Header(default=None, alias="X-Edit-Token"),
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
):
    if not x_edit_token and not x_session_token:
        raise HTTPException(status_code=401, detail="X-Edit-Token or X-Session-Token required")

    async with get_db() as db:
        async with db.execute("SELECT * FROM events WHERE id = ?", (event_id,)) as cursor:
            event = await cursor.fetchone()

        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")

        _ensure_event_open(event)
        _validate_availability(body.availability, event)
        _check_gm_request(body.as_gm, x_admin_token, event)

        now = datetime.now(tz=timezone.utc).isoformat()
        submission_id: Optional[str] = None

        if x_session_token:
            token_hash = hash_token(x_session_token)
            async with db.execute(
                "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
                (token_hash,),
            ) as cursor:
                session = await cursor.fetchone()

            if session is None:
                raise HTTPException(status_code=401, detail="Invalid session token")

            session_expiry = datetime.fromisoformat(session["expires_at"])
            if session_expiry.tzinfo is None:
                session_expiry = session_expiry.replace(tzinfo=timezone.utc)
            if datetime.now(tz=timezone.utc) > session_expiry:
                raise HTTPException(status_code=401, detail="Session expired")

            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND account_id=?",
                (event_id, session["account_id"]),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=404, detail="No submission found for this account")

            submission_id = sub["id"]

        elif x_edit_token:
            edit_token_hash = hash_token(x_edit_token)
            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND edit_token_hash=?",
                (event_id, edit_token_hash),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=401, detail="Invalid edit token")

            submission_id = sub["id"]

        # Replace only what falls inside the event's current window, so that answers
        # preserved from an earlier, wider window survive a respondent's edit and come
        # back if the admin re-expands the window.
        await _clear_in_window(db, submission_id, event)

        # Clients submit the event's own local grid; storage is UTC.
        for item in body.availability:
            utc_date, utc_slot = local_to_utc(item.date, item.slot, event["timezone"])
            await db.execute(
                "INSERT INTO availability (submission_id, avail_date, slot, status) VALUES (?, ?, ?, ?)",
                (submission_id, utc_date, utc_slot, item.status),
            )

        await db.execute(
            "UPDATE submissions SET updated_at=? WHERE id=?", (now, submission_id)
        )
        await _apply_gm(db, event_id, submission_id, body.as_gm)
        await db.commit()

    return {"submission_id": submission_id}


@router.get("/events/{event_id}/submissions/me")
async def get_my_submission(
    event_id: str,
    x_edit_token: Optional[str] = Header(default=None, alias="X-Edit-Token"),
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    if not x_edit_token and not x_session_token:
        raise HTTPException(status_code=401, detail="X-Edit-Token or X-Session-Token required")

    async with get_db() as db:
        async with db.execute("SELECT * FROM events WHERE id = ?", (event_id,)) as cursor:
            event = await cursor.fetchone()

        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")

        submission_id: Optional[str] = None

        if x_session_token:
            token_hash = hash_token(x_session_token)
            async with db.execute(
                "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
                (token_hash,),
            ) as cursor:
                session = await cursor.fetchone()

            if session is None:
                raise HTTPException(status_code=401, detail="Invalid session token")

            session_expiry = datetime.fromisoformat(session["expires_at"])
            if session_expiry.tzinfo is None:
                session_expiry = session_expiry.replace(tzinfo=timezone.utc)
            if datetime.now(tz=timezone.utc) > session_expiry:
                raise HTTPException(status_code=401, detail="Session expired")

            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND account_id=?",
                (event_id, session["account_id"]),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=404, detail="No submission found")

            submission_id = sub["id"]

        elif x_edit_token:
            edit_token_hash = hash_token(x_edit_token)
            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND edit_token_hash=?",
                (event_id, edit_token_hash),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=401, detail="Invalid edit token")

            submission_id = sub["id"]

        async with db.execute(
            "SELECT avail_date, slot, status FROM availability WHERE submission_id=?",
            (submission_id,),
        ) as cursor:
            rows = await cursor.fetchall()

    # Stored UTC → the event's local grid, dropping anything the current window hides.
    availability = []
    for r in rows:
        if not in_event_window(
            r["avail_date"], r["slot"], event["timezone"],
            event["window_start"], event["window_end"],
            event["day_start_slot"], event["day_end_slot"],
        ):
            continue
        local_date, local_slot = utc_to_local(r["avail_date"], r["slot"], event["timezone"])
        availability.append({"date": local_date, "slot": local_slot, "status": r["status"]})

    return {"availability": availability}


@router.delete("/events/{event_id}/submissions", status_code=204)
async def delete_submission(
    event_id: str,
    x_edit_token: Optional[str] = Header(default=None, alias="X-Edit-Token"),
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    """Withdraw a response. Availability rows cascade-delete with the submission."""
    if not x_edit_token and not x_session_token:
        raise HTTPException(status_code=401, detail="X-Edit-Token or X-Session-Token required")

    async with get_db() as db:
        async with db.execute("SELECT id FROM events WHERE id = ?", (event_id,)) as cursor:
            event = await cursor.fetchone()

        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")

        submission_id: Optional[str] = None

        if x_session_token:
            token_hash = hash_token(x_session_token)
            async with db.execute(
                "SELECT account_id, expires_at FROM account_sessions WHERE token_hash = ?",
                (token_hash,),
            ) as cursor:
                session = await cursor.fetchone()

            if session is None:
                raise HTTPException(status_code=401, detail="Invalid session token")

            session_expiry = datetime.fromisoformat(session["expires_at"])
            if session_expiry.tzinfo is None:
                session_expiry = session_expiry.replace(tzinfo=timezone.utc)
            if datetime.now(tz=timezone.utc) > session_expiry:
                raise HTTPException(status_code=401, detail="Session expired")

            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND account_id=?",
                (event_id, session["account_id"]),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=404, detail="No submission found")

            submission_id = sub["id"]

        elif x_edit_token:
            edit_token_hash = hash_token(x_edit_token)
            async with db.execute(
                "SELECT id FROM submissions WHERE event_id=? AND edit_token_hash=?",
                (event_id, edit_token_hash),
            ) as cursor:
                sub = await cursor.fetchone()

            if sub is None:
                raise HTTPException(status_code=401, detail="Invalid edit token")

            submission_id = sub["id"]

        await db.execute("DELETE FROM submissions WHERE id=?", (submission_id,))
        await db.commit()
