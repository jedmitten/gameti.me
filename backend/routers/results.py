from collections import defaultdict

from fastapi import APIRouter

from ..database import get_db, load_open_event
from ..slots import event_local

router = APIRouter(tags=["results"])


@router.get("/events/{event_id}/results")
async def get_results(event_id: str):
    async with get_db() as db:
        event = await load_open_event(db, event_id)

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

    # The event creator's own answer, if they chose to answer as GM.
    gm_id = event["gm_submission_id"]

    # Availability is stored in UTC, so it is converted back to the event's own local
    # grid and aggregated here rather than with a SQL GROUP BY: the UTC value of a given
    # local hour shifts with daylight saving, so the mapping is not a fixed expression.
    # Marks outside the current window are hidden, never deleted — re-expanding the
    # window brings them back.
    tallies: dict[tuple[str, int], dict[str, int]] = defaultdict(lambda: {"yes": 0, "maybe": 0})
    gm_marks: dict[tuple[str, int], str] = {}
    for r in rows:
        local = event_local(r["avail_date"], r["slot"], event)
        if local is None:
            continue
        tallies[local][r["status"]] += 1
        if r["submission_id"] == gm_id:
            gm_marks[local] = r["status"]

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
