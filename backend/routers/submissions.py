from datetime import datetime, timezone
from typing import Optional
import uuid

from fastapi import APIRouter, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..crypto import (
    encrypt,
    generate_token,
    hash_passphrase,
    hash_token,
    hmac_name_in_event,
    hmac_username,
    verify_token,
)
from ..database import get_db, load_open_event
from ..sessions import create_session, get_session_account
from ..slots import event_local, local_to_utc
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


async def _own_submission_id(db, event_id: str, edit_token: Optional[str],
                             session_token: Optional[str]) -> str:
    """The caller's own submission in this event, from their session or edit token."""
    if session_token:
        account = await get_session_account(session_token, db)
        query, arg = "account_id=?", account["id"]
    elif edit_token:
        query, arg = "edit_token_hash=?", hash_token(edit_token)
    else:
        raise HTTPException(status_code=401, detail="X-Edit-Token or X-Session-Token required")

    async with db.execute(
        f"SELECT id FROM submissions WHERE event_id=? AND {query}", (event_id, arg)
    ) as cursor:
        sub = await cursor.fetchone()

    if sub is None:
        if session_token:
            raise HTTPException(status_code=404, detail="No submission found")
        raise HTTPException(status_code=401, detail="Invalid edit token")
    return sub["id"]


async def _insert_availability(db, submission_id: str, items: list[AvailabilityItem],
                               event) -> None:
    """Clients submit the event's own local grid; storage is UTC."""
    rows = []
    for item in items:
        utc_date, utc_slot = local_to_utc(item.date, item.slot, event["timezone"])
        rows.append((submission_id, utc_date, utc_slot, item.status))
    await db.executemany(
        "INSERT INTO availability (submission_id, avail_date, slot, status) VALUES (?, ?, ?, ?)",
        rows,
    )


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
        if event_local(r["avail_date"], r["slot"], event)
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
        event = await load_open_event(db, event_id)
        _validate_availability(body.availability, event)
        _check_gm_request(body.as_gm, x_admin_token, event)

        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=422, detail="name must not be empty")

        account_id: Optional[str] = None
        now = datetime.now(tz=timezone.utc).isoformat()

        session_token: Optional[str] = None
        if x_session_token:
            account_id = (await get_session_account(x_session_token, db))["id"]

        elif body.create_account and body.email and body.passphrase:
            # Inline registration, validated like /accounts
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
            # Sign the new account holder in, so they can come back and edit.
            session_token = await create_session(db, account_id)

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

        # Named events keep the name (encrypted) to show beside the answers.
        name_enc = encrypt(name) if event["show_names"] else None

        # Anonymous respondents get an edit token; account holders use their session.
        edit_token = generate_token() if account_id is None else None
        edit_token_hash = hash_token(edit_token) if edit_token else None

        if existing_sub is not None:
            if not account_id or existing_sub["account_id"] != account_id:
                raise HTTPException(status_code=409, detail="Name already taken in this event")

            submission_id = existing_sub["id"]
            await db.execute(
                "UPDATE submissions SET account_id=?, edit_token_hash=?, name_enc=?, updated_at=? "
                "WHERE id=?",
                (account_id, edit_token_hash, name_enc, now, submission_id),
            )
            # Replace only what falls inside the event's current window. Answers preserved
            # from an earlier, wider window stay untouched so a later re-expansion
            # restores them.
            await _clear_in_window(db, submission_id, event)
        else:
            submission_id = str(uuid.uuid4())
            await db.execute(
                """
                INSERT INTO submissions
                    (id, event_id, account_id, name_hmac, name_enc, edit_token_hash,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (submission_id, event_id, account_id, name_hmac, name_enc, edit_token_hash,
                 now, now),
            )

        await _insert_availability(db, submission_id, body.availability, event)

        await _apply_gm(db, event_id, submission_id, body.as_gm)
        await db.commit()

    return JSONResponse(
        status_code=201,
        content={"submission_id": submission_id, "edit_token": edit_token,
                 "session_token": session_token},
    )


@router.put("/events/{event_id}/submissions", status_code=200)
async def update_submission(
    event_id: str,
    body: UpdateAvailabilityRequest,
    x_edit_token: Optional[str] = Header(default=None, alias="X-Edit-Token"),
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
    x_admin_token: Optional[str] = Header(default=None, alias="X-Admin-Token"),
):
    async with get_db() as db:
        event = await load_open_event(db, event_id)
        _validate_availability(body.availability, event)
        _check_gm_request(body.as_gm, x_admin_token, event)

        now = datetime.now(tz=timezone.utc).isoformat()
        submission_id = await _own_submission_id(db, event_id, x_edit_token, x_session_token)

        # Replace only what falls inside the event's current window, so that answers
        # preserved from an earlier, wider window survive a respondent's edit and come
        # back if the admin re-expands the window.
        await _clear_in_window(db, submission_id, event)

        await _insert_availability(db, submission_id, body.availability, event)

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
    async with get_db() as db:
        event = await load_open_event(db, event_id)
        submission_id = await _own_submission_id(db, event_id, x_edit_token, x_session_token)

        async with db.execute(
            "SELECT avail_date, slot, status FROM availability WHERE submission_id=?",
            (submission_id,),
        ) as cursor:
            rows = await cursor.fetchall()

    # Stored UTC → the event's local grid, dropping anything the current window hides.
    availability = []
    for r in rows:
        local = event_local(r["avail_date"], r["slot"], event)
        if local:
            availability.append({"date": local[0], "slot": local[1], "status": r["status"]})

    return {"availability": availability}


@router.delete("/events/{event_id}/submissions", status_code=204)
async def delete_submission(
    event_id: str,
    x_edit_token: Optional[str] = Header(default=None, alias="X-Edit-Token"),
    x_session_token: Optional[str] = Header(default=None, alias="X-Session-Token"),
):
    """Withdraw a response. Availability rows cascade-delete with the submission."""
    async with get_db() as db:
        event = await load_open_event(db, event_id)
        submission_id = await _own_submission_id(db, event_id, x_edit_token, x_session_token)

        await db.execute("DELETE FROM submissions WHERE id=?", (submission_id,))
        # A withdrawn GM is no GM.
        await _apply_gm(db, event_id, submission_id, False)
        await db.commit()
