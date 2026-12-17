"""Turn a channel's messages into structured availability with Claude."""
from datetime import date

import anthropic

from bot.models import ChatMessage, Extraction

MODEL = "claude-opus-5-5"

SYSTEM = """\
You read a tabletop gaming group's Discord scheduling chat and record who can \
make which session date.

First work out which session is being scheduled now. Compare the dates in the \
chat with today: if a date was locked in and has passed, that session was \
played (unless the chat says it was cancelled), and the group is now \
scheduling the one after it. Record only candidate dates and answers for the \
session being scheduled now. Dates proposed for it that passed without being \
picked still count; earlier rounds of scheduling for sessions already played \
do not.

Rules:
- Resolve relative dates ("next Friday", "the 9th") against the timestamp of the \
message that says them. Output dates as YYYY-MM-DD.
- A person's latest statement about a date replaces their earlier ones.
- "yes" = they said they can come. "maybe" = conditional, unsure, or checking. \
"no" = they can't. If they never addressed a date, give no answer for it.
- If someone else speaks for a person ("everyone but Will can do either day") \
and that person never confirmed it, record it with inferred=true. Never infer \
for the person the speaker excludes.
- Preferring another date is not a "no". Rick saying he'd rather play the 9th \
still leaves the 8th as yes or maybe, depending on what he said about it.
- Keep each note short and factual, e.g. "Nov 30: son has an event that day; \
checking". Notes matter most for maybe and no.
- Use author names exactly as written in the transcript.
- message_id must be the id in brackets of the message the answer comes from \
(for an inferred answer, the message of the person who spoke for them).
- Ignore chatter that has nothing to do with scheduling.
- required_people: whoever the game can't run without, usually the GM (look for \
"GM" or "DM" in a name, or who runs the game).
"""


def transcript(messages: list[ChatMessage]) -> str:
    lines = []
    for m in messages:
        reply = f" (reply to {m.reply_to})" if m.reply_to else ""
        text = m.content.replace("\n", " / ")
        lines.append(f"[{m.id}] {m.timestamp} {m.author}{reply}: {text}")
    return "\n".join(lines)


async def extract(
    client: anthropic.AsyncAnthropic,
    messages: list[ChatMessage],
    today: date,
    channel_name: str = "",
    gms: tuple[str, ...] = (),
) -> Extraction:
    """One structured-output call over the whole recent transcript.

    Raises ExtractionRefused if the model declines; the caller keeps the last
    good grid in that case.
    """
    where = f" from #{channel_name}" if channel_name else ""
    prompt = (
        f"Today is {today.isoformat()} ({today.strftime('%A')}).\n"
        + (f"Registered GM{'s' if len(gms) > 1 else ''}: {', '.join(gms)}.\n" if gms else "")
        + f"Messages{where}, oldest first:\n\n{transcript(messages)}"
    )
    response = await client.beta.messages.parse(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": prompt}],
        output_format=Extraction,
        output_config={"effort": "low"},
        # Re-run on another model if this one declines, instead of failing.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal" or response.parsed_output is None:
        raise ExtractionRefused(response.stop_reason or "no output")
    return response.parsed_output


class ExtractionRefused(RuntimeError):
    pass


class ClaudeExtractor:
    """The one place chat leaves the machine. Anything with the same call
    signature can replace it, e.g. a local model behind an OpenAI-compatible
    endpoint, as long as it returns an Extraction."""
    name = f"Anthropic's Claude API ({MODEL})"

    def __init__(self, client: anthropic.AsyncAnthropic | None = None):
        self.client = client or anthropic.AsyncAnthropic()

    async def __call__(self, messages: list[ChatMessage], today: date,
                       channel_name: str = "", gms: tuple[str, ...] = ()) -> Extraction:
        return await extract(self.client, messages, today, channel_name, gms)
