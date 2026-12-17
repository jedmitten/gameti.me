from collections import defaultdict

from fastapi import APIRouter, HTTPException

from ..database import get_db
from ..slots import in_event_window, utc_to_local

router = APIRouter(tags=["results"])


@router.get("/events/{event_id}/results")
async def get_results(event_id: str):
    async with get_db() as db:
        async with db.execute(
            "SELECT * FROM events WHERE id = ?", (event_id,)
        ) as cursor:
            event = await cursor.fetchone()

        if event is None:
            raise HTTPException(status_code=404, detail="Event not found")

        if event["deleted_at"] is not None:
            raise HTTPException(status_code=410, detail="Event has been deleted")

        async with db.execute(
            "SELECT COUNT(*) as cnt FROM submissions WHERE event_id = ?", (event_id,)
        ) as cursor:
            count_row = await cursor.fetchone()

        async with db.execute(
            """
            SELECT a.avail_date, a.slot, a.status, a.submission_id
            FROM availability a
            JOIN submissions s ON s.id = a.submission_id
            WHERE s.event_id = ?
            """,
            (event_id,),
        ) as cursor:
            rows = await cursor.fetchall()

        # The GM is the event creator, when they chose to answer as GM. A withdrawn
        # submission leaves a dangling id behind, which counts as no GM.
        async with db.execute(
            "SELECT 1 FROM submissions WHERE id = ? AND event_id = ?",
            (event["gm_submission_id"], event_id),
        ) as cursor:
            gm_id = event["gm_submission_id"] if await cursor.fetchone() else None

    # Availability is stored in UTC, so it is converted back to the event's own local
    # grid and aggregated here rather than with a SQL GROUP BY: the UTC value of a given
    # local hour shifts with daylight saving, so the mapping is not a fixed expression.
    # Marks outside the current window are hidden, never deleted — re-expanding the
    # window brings them back.
    tallies: dict[tuple[str, int], dict[str, int]] = defaultdict(lambda: {"yes": 0, "maybe": 0})
    gm_marks: dict[tuple[str, int], str] = {}
    for r in rows:
        if not in_event_window(
            r["avail_date"], r["slot"], event["timezone"],
            event["window_start"], event["window_end"],
            event["day_start_slot"], event["day_end_slot"],
        ):
            continue
        local_date, local_slot = utc_to_local(r["avail_date"], r["slot"], event["timezone"])
        tallies[(local_date, local_slot)][r["status"]] += 1
        if r["submission_id"] == gm_id:
            gm_marks[(local_date, local_slot)] = r["status"]

    # Options, not decisions: every slot is listed. The GM's answer and how many
    # can't make it are shown beside each one for the group to weigh.
    respondents = count_row["cnt"]
    slots = [
        {
            "date": date,
            "slot": slot,
            "yes": counts["yes"],
            "maybe": counts["maybe"],
            "unavailable": respondents - counts["yes"] - counts["maybe"],
            "gm": gm_marks.get((date, slot), "no") if gm_id else None,
            "score": counts["yes"] * 2 + counts["maybe"],
        }
        for (date, slot), counts in tallies.items()
    ]
    slots.sort(key=lambda s: (-s["score"], s["date"], s["slot"]))

    return {
        "respondent_count": respondents,
        "has_gm": gm_id is not None,
        "slots": slots,
    }
