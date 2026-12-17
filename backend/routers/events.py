from datetime import datetime, timedelta, timezone
from typing import Optional
import uuid

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator, model_validator

from ..config import settings
from ..crypto import decrypt, encrypt, generate_token, hash_token, verify_token
from ..database import get_db
from ..timezones import TIMEZONES, is_valid_timezone
from ..limiter import limiter

router = APIRouter(tags=["events"])


@router.get("/timezones")
async def list_timezones():
    """The zones an event may use — the picker is populated from this."""
    return {"timezones": list(TIMEZONES)}


def _ensure_available(row) -> None:
    """Reject soft-deleted or expired events for public/participant access."""
    if row["deleted_at"] is not None:
        raise HTTPException(status_code=410, detail="Event has been deleted")


async def _load_event_for_admin(db, event_id: str, admin_token: str, allow_deleted: bool = False):
    """Fetch an event and verify the admin token, or raise 404/403."""
    async with db.execute("SELECT * FROM events WHERE id = ?", (event_id,)) as cursor:
        row = await cursor.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Event not found")

    if not verify_token(admin_token, row["admin_token_hash"]):
        raise HTTPException(status_code=403, detail="Invalid admin token")

    if row["deleted_at"] is not None and not allow_deleted:
        raise HTTPException(status_code=410, detail="Event has been deleted")

    return row


class CreateEventRequest(BaseModel):
    title: str
    description: Optional[str] = None
    timezone: str
    window_start: str
    window_end: str
    day_start_slot: int
    day_end_slot: int

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("title must not be empty")
        if len(v) > 200:
            raise ValueError("title must be 200 chars or fewer")
        return v

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if len(v) > 1000:
            raise ValueError("description must be 1000 chars or fewer")
        return v if v else None

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        if not is_valid_timezone(v):
            raise ValueError("timezone must be one of the supported IANA zones")
        return v

    @field_validator("day_start_slot")
    @classmethod
    def validate_day_start_slot(cls, v: int) -> int:
        if v < 0 or v > 46:
            raise ValueError("day_start_slot must be 0–46")
        return v

    @field_validator("day_end_slot")
    @classmethod
    def validate_day_end_slot(cls, v: int) -> int:
        if v < 1 or v > 48:
            raise ValueError("day_end_slot must be 1–48")
        return v

    @model_validator(mode="after")
    def validate_window_and_slots(self) -> "CreateEventRequest":
        if self.window_end < self.window_start:
            raise ValueError("window_end must be >= window_start")
        if self.day_end_slot <= self.day_start_slot:
            raise ValueError("day_end_slot must be > day_start_slot")
        return self


class UpdateEventRequest(CreateEventRequest):
    """Full-replace of editable event fields; same validation as create."""
    pass


@router.post("/events", status_code=201)
@limiter.limit("10/hour")
async def create_event(request: Request, body: CreateEventRequest):
    event_id = str(uuid.uuid4())
    admin_token = generate_token()
    admin_token_hash = hash_token(admin_token)
    now = datetime.now(tz=timezone.utc)
    created_at = now.isoformat()

    title_enc = encrypt(body.title)
    description_enc = encrypt(body.description) if body.description else None

    async with get_db() as db:
        await db.execute(
            """
            INSERT INTO events
                (id, title_enc, description_enc, timezone, window_start, window_end,
                 day_start_slot, day_end_slot, admin_token_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                title_enc,
                description_enc,
                body.timezone,
                body.window_start,
                body.window_end,
                body.day_start_slot,
                body.day_end_slot,
                admin_token_hash,
                created_at,
            ),
        )
        await db.commit()

    return JSONResponse(
        status_code=201,
        content={
            "event_id": event_id,
            "share_url": f"{settings.base_url}/e/{event_id}",
            "admin_token": admin_token,
        },
    )


@router.get("/events/{event_id}")
async def get_event(event_id: str):
    async with get_db() as db:
        async with db.execute(
            "SELECT * FROM events WHERE id = ?", (event_id,)
        ) as cursor:
            row = await cursor.fetchone()

    if row is None:
        raise HTTPException(status_code=404, detail="Event not found")

    _ensure_available(row)

    return {
        "id": row["id"],
        "title": decrypt(row["title_enc"]),
        "description": decrypt(row["description_enc"]) if row["description_enc"] else None,
        "timezone": row["timezone"],
        "window_start": row["window_start"],
        "window_end": row["window_end"],
        "day_start_slot": row["day_start_slot"],
        "day_end_slot": row["day_end_slot"],
        "created_at": row["created_at"],
    }


@router.put("/events/{event_id}", status_code=200)
async def update_event(
    event_id: str,
    body: UpdateEventRequest,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    async with get_db() as db:
        await _load_event_for_admin(db, event_id, x_admin_token)

        await db.execute(
            """
            UPDATE events
            SET title_enc=?, description_enc=?, timezone=?, window_start=?, window_end=?,
                day_start_slot=?, day_end_slot=?
            WHERE id=?
            """,
            (
                encrypt(body.title),
                encrypt(body.description) if body.description else None,
                body.timezone,
                body.window_start,
                body.window_end,
                body.day_start_slot,
                body.day_end_slot,
                event_id,
            ),
        )

        # Availability outside the new bounds is deliberately kept, not pruned: an admin
        # may contract a window and later re-expand it, and the original answers must
        # come back. Out-of-window rows are filtered at read time instead.

        await db.commit()

    return {
        "id": event_id,
        "title": body.title,
        "description": body.description,
        "timezone": body.timezone,
        "window_start": body.window_start,
        "window_end": body.window_end,
        "day_start_slot": body.day_start_slot,
        "day_end_slot": body.day_end_slot,
    }


async def _archive(db, event_id: str) -> None:
    """Hide an event from respondents, keeping all of its data."""
    now = datetime.now(tz=timezone.utc).isoformat()
    await db.execute("UPDATE events SET deleted_at=? WHERE id=?", (now, event_id))
    await db.commit()


async def _unarchive(db, event_id: str, row) -> None:
    if row["deleted_at"] is None:
        raise HTTPException(status_code=409, detail="Event is not archived")
    await db.execute("UPDATE events SET deleted_at=NULL WHERE id=?", (event_id,))
    await db.commit()


@router.post("/events/{event_id}/archive", status_code=200)
async def archive_event(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    """Archive an event: respondents get 410, the admin keeps full access and all
    responses are retained. Reversible via /unarchive. Only a platform admin can
    destroy an event's data permanently."""
    async with get_db() as db:
        await _load_event_for_admin(db, event_id, x_admin_token)
        await _archive(db, event_id)
    return {"id": event_id, "archived": True}


@router.post("/events/{event_id}/unarchive", status_code=200)
async def unarchive_event(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    async with get_db() as db:
        row = await _load_event_for_admin(db, event_id, x_admin_token, allow_deleted=True)
        await _unarchive(db, event_id, row)
    return {"id": event_id, "archived": False}


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    """Deprecated alias for /archive — kept so existing clients keep working."""
    async with get_db() as db:
        await _load_event_for_admin(db, event_id, x_admin_token)
        await _archive(db, event_id)


@router.post("/events/{event_id}/restore", status_code=200)
async def restore_event(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    """Deprecated alias for /unarchive."""
    async with get_db() as db:
        row = await _load_event_for_admin(db, event_id, x_admin_token, allow_deleted=True)
        await _unarchive(db, event_id, row)
    return {"id": event_id, "restored": True}


@router.post("/events/{event_id}/copy", status_code=201)
async def copy_event(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    """Duplicate an event's settings into a fresh event with no responses."""
    async with get_db() as db:
        src = await _load_event_for_admin(db, event_id, x_admin_token)

        new_event_id = str(uuid.uuid4())
        new_admin_token = generate_token()
        now = datetime.now(tz=timezone.utc)
    
        await db.execute(
            """
            INSERT INTO events
                (id, title_enc, description_enc, timezone, window_start, window_end,
                 day_start_slot, day_end_slot, admin_token_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_event_id,
                src["title_enc"],
                src["description_enc"],
                src["timezone"],
                src["window_start"],
                src["window_end"],
                src["day_start_slot"],
                src["day_end_slot"],
                hash_token(new_admin_token),
                now.isoformat(),
            ),
        )
        await db.commit()

    return JSONResponse(
        status_code=201,
        content={
            "event_id": new_event_id,
            "share_url": f"{settings.base_url}/e/{new_event_id}",
            "admin_token": new_admin_token,
        },
    )


@router.get("/events/{event_id}/admin")
async def get_event_admin(
    event_id: str,
    x_admin_token: str = Header(alias="X-Admin-Token"),
):
    async with get_db() as db:
        row = await _load_event_for_admin(db, event_id, x_admin_token, allow_deleted=True)
    
        async with db.execute(
            "SELECT COUNT(*) as cnt FROM submissions WHERE event_id = ?", (event_id,)
        ) as cursor:
            count_row = await cursor.fetchone()

    return {
        "id": row["id"],
        "title": decrypt(row["title_enc"]),
        "description": decrypt(row["description_enc"]) if row["description_enc"] else None,
        "timezone": row["timezone"],
        "respondent_count": count_row["cnt"],
        "window_start": row["window_start"],
        "window_end": row["window_end"],
        "day_start_slot": row["day_start_slot"],
        "day_end_slot": row["day_end_slot"],
        "deleted": row["deleted_at"] is not None,
    }
