from collections import defaultdict

from fastapi import APIRouter

from ..crypto import decrypt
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

        names: dict[str, str] = {}
        if event["show_names"]:
            async with db.execute(
                "SELECT id, name_enc FROM submissions WHERE event_id = ?", (event_id,)
            ) as cursor:
                # A deleted account's name is gone; its answers still count.
                names = {r["id"]: decrypt(r["name_enc"]) if r["name_enc"] else "Someone"
                         for r in await cursor.fetchall()}

    # The event creator's own answer, if they chose to answer as GM.
    gm_id = event["gm_submission_id"]

    # Availability is stored in UTC, so it is converted back to the event's own local
    # grid and aggregated here rather than with a SQL GROUP BY: the UTC value of a given
    # local hour shifts with daylight saving, so the mapping is not a fixed expression.
    # Marks outside the current window are hidden, never deleted — re-expanding the
    # window brings them back.
    tallies: dict[tuple[str, int], dict[str, int]] = defaultdict(lambda: {"yes": 0, "maybe": 0})
    who: dict[tuple[str, int], dict[str, list[str]]] = defaultdict(
        lambda: {"yes": [], "maybe": []})
    gm_marks: dict[tuple[str, int], str] = {}
    for r in rows:
        local = event_local(r["avail_date"], r["slot"], event)
        if local is None:
            continue
        tallies[local][r["status"]] += 1
        if names:
            who[local][r["status"]].append(names[r["submission_id"]])
        if r["submission_id"] == gm_id:
            gm_marks[local] = r["status"]

    # Options, not decisions: every slot is listed. The GM's answer and how many
    # can't make it are shown beside each one for the group to weigh.
    respondents = count_row["cnt"]
    slots = []
    for (date, slot), counts in tallies.items():
        entry = {
            "date": date,
            "slot": slot,
            "yes": counts["yes"],
            "maybe": counts["maybe"],
            "unavailable": respondents - counts["yes"] - counts["maybe"],
            "gm": gm_marks.get((date, slot), "no") if gm_id else None,
            "score": counts["yes"] * 2 + counts["maybe"],
        }
        if names:
            answered = set(who[(date, slot)]["yes"] + who[(date, slot)]["maybe"])
            entry["yes_names"] = sorted(who[(date, slot)]["yes"])
            entry["maybe_names"] = sorted(who[(date, slot)]["maybe"])
            entry["unavailable_names"] = sorted(n for n in names.values() if n not in answered)
        slots.append(entry)
    slots.sort(key=lambda s: (-s["score"], s["date"], s["slot"]))

    result = {
        "respondent_count": respondents,
        "show_names": bool(event["show_names"]),
        "has_gm": gm_id is not None,
        "slots": slots,
    }
    if names:
        result["respondents"] = sorted(names.values())
        result["gm_name"] = names.get(gm_id)
    return result
