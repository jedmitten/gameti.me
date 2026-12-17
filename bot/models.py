"""Data shapes shared by extraction, the grid, rendering and the bot."""
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["yes", "maybe", "no"]


@dataclass(frozen=True)
class ChatMessage:
    """One Discord message, flattened to what extraction needs."""
    id: str
    author: str          # server display name, e.g. "Hida Himeji (Josh)"
    timestamp: str       # ISO 8601 in the group's timezone
    content: str
    reply_to: str = ""   # id of the message this replies to, if any


class Answer(BaseModel):
    """One person's latest stance on one date."""
    person: str = Field(description="Author name exactly as it appears in the transcript")
    date: str = Field(description="Calendar date, YYYY-MM-DD")
    status: Status
    inferred: bool = Field(
        description="True when someone else spoke for this person and they never "
                    "confirmed it themselves"
    )
    note: str = Field(description="Short paraphrase of what was said, with who said it; "
                                  "empty if nothing worth noting")
    message_id: str = Field(description="Id of the message this answer comes from")


class Extraction(BaseModel):
    """Everything the model pulls out of a scheduling channel."""
    session_label: str = Field(description="Which session is being scheduled, in a few words, "
                                           "e.g. 'next session after the Dec 12 game' or "
                                           "'session 14'")
    last_session_date: str = Field(description="YYYY-MM-DD of the most recent session that "
                                               "was actually played, if the chat shows one; "
                                               "else empty")
    people: list[str] = Field(description="Everyone taking part in scheduling, as named in "
                                          "the transcript, in order of first appearance")
    required_people: list[str] = Field(default_factory=list,
                                       description="People the game can't run without, such as "
                                                   "the GM, named exactly as in people")
    candidate_dates: list[str] = Field(description="Every date proposed for a session, "
                                                   "YYYY-MM-DD, ascending")
    answers: list[Answer]
    confirmed_date: str = Field(description="YYYY-MM-DD if the group clearly locked in a "
                                            "date, else empty")
    proposed_time: str = Field(description="Start time and place mentioned for the leading "
                                           "date, e.g. '6pm at Tom's'; empty if none")
    open_question: str = Field(description="One sentence: what the group is still waiting "
                                           "on, naming who; empty if nothing")


@dataclass(frozen=True)
class Override:
    """An answer a player set with /gametime set or a button. It beats what the
    chat says, until that person says something newer in the chat."""
    person: str          # display name when they set it; the bot swaps in the current one
    date: str
    status: Status
    note: str = ""
    user_id: str = ""    # Discord user id: survives nickname changes
    at: str = ""         # ISO 8601 UTC, when it was set


Role = Literal["gm", "player"]
GmsNeeded = Literal["all", "any"]


@dataclass(frozen=True)
class Roster:
    """Who runs and who plays in one channel's campaign, and when a date works.

    Registered with /gametime role and /gametime rules. With no GM registered,
    the GMs are the model's guess from the chat (guessed=True).
    """
    gms: tuple[str, ...] = ()
    players: tuple[str, ...] = ()
    gms_needed: GmsNeeded = "all"   # "any": co-GMs, one of them is enough
    max_absent: int = 1             # players who can miss and the game still runs
    guessed: bool = False
