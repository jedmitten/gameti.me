"""Merge extracted answers and explicit overrides into a grid, and read an
outlook off it. Pure functions: no Discord, no network."""
from dataclasses import dataclass, field, replace
from datetime import date as _date, datetime, timezone

from bot.models import Answer, Extraction, Override, Roster, Status

MAX_PAST_DATES = 2
MAX_DATES = 10
DISCORD_EPOCH_MS = 1420070400000


@dataclass(frozen=True)
class Cell:
    status: Status | None = None   # None = didn't say
    inferred: bool = False
    note: str = ""
    explicit: bool = False         # set by the player with /gametime set


@dataclass
class Grid:
    today: str
    people: list[str]
    dates: list[str]
    cells: dict[tuple[str, str], Cell] = field(default_factory=dict)
    footer: str = ""
    roster: Roster = field(default_factory=Roster)

    def cell(self, person: str, day: str) -> Cell:
        return self.cells.get((person, day), Cell())

    def is_past(self, day: str) -> bool:
        return day < self.today

    @property
    def future_dates(self) -> list[str]:
        return [d for d in self.dates if not self.is_past(d)]


def _valid(day: str) -> bool:
    try:
        _date.fromisoformat(day)
        return True
    except ValueError:
        return False


def _pick_dates(all_dates: set[str], today: str) -> list[str]:
    past = sorted(d for d in all_dates if d < today)[-MAX_PAST_DATES:]
    future = sorted(d for d in all_dates if d >= today)
    room = max(MAX_DATES - len(future), 0)
    return (past[-room:] if room else []) + future[:MAX_DATES]


def message_time(message_id: str) -> datetime | None:
    """When a Discord message was sent, read from its snowflake id."""
    try:
        ms = (int(message_id) >> 22) + DISCORD_EPOCH_MS
    except ValueError:
        return None
    return datetime.fromtimestamp(ms / 1000, timezone.utc)


def _chat_is_newer(answer: Answer, override: Override) -> bool:
    """A person's own later chat message beats an earlier button click."""
    if answer.inferred or not override.at:
        return False
    sent = message_time(answer.message_id)
    return bool(sent and sent > datetime.fromisoformat(override.at))


def build_grid(ext: Extraction, overrides: list[Override], today: _date,
               roster: Roster | None = None) -> Grid:
    """roster: the channel's registered GMs, players and rules. Registered
    people show up even before they've said anything."""
    roster = roster or Roster()
    if not roster.gms:
        guess = tuple(p for p in ext.required_people if p)
        roster = replace(roster, gms=guess, guessed=bool(guess))
    today_s = today.isoformat()
    people: list[str] = []
    for name in [*roster.gms, *ext.people, *roster.players, *(a.person for a in ext.answers),
                 *(o.person for o in overrides)]:
        if name and name not in people:
            people.append(name)

    answers = {(a.person, a.date): a for a in ext.answers if _valid(a.date)}
    cells: dict[tuple[str, str], Cell] = {
        key: Cell(a.status, a.inferred, a.note) for key, a in answers.items()}
    for o in overrides:
        chat = answers.get((o.person, o.date))
        if not (chat and _chat_is_newer(chat, o)):
            cells[(o.person, o.date)] = Cell(o.status, False, o.note, explicit=True)

    all_dates = {d for d in ext.candidate_dates if _valid(d)} | {d for _, d in cells}
    dates = _pick_dates(all_dates, today_s)

    grid = Grid(today=today_s, people=people, dates=dates, cells=cells, roster=roster)
    grid.footer = waiting_on(ext.open_question) if ext.open_question else _latest_concern(grid)
    return grid


def _latest_concern(grid: Grid) -> str:
    """Fallback footer: a note on an upcoming maybe or no."""
    for day in grid.future_dates:
        for person in grid.people:
            c = grid.cell(person, day)
            if c.status in ("maybe", "no") and c.note:
                return f"{person}, {label(day)}: {c.note}"
    return ""


@dataclass(frozen=True)
class DateOutlook:
    date: str
    yes: list[str]
    maybe: list[str]
    no: list[str]
    unknown: list[str]
    inferred: list[str]
    roster: Roster = field(default_factory=Roster)

    @property
    def gms_out(self) -> list[str]:
        return [p for p in self.roster.gms if p in self.no]

    @property
    def players_out(self) -> list[str]:
        return [p for p in self.no if p not in self.roster.gms]

    @property
    def gm_problem(self) -> bool:
        """No game: a required GM is out ("all"), or every GM is out ("any")."""
        gms, out = self.roster.gms, self.gms_out
        if not gms:
            return False
        return bool(out) if self.roster.gms_needed == "all" else len(out) == len(gms)

    @property
    def workable(self) -> bool:
        return not self.gm_problem and len(self.players_out) <= self.roster.max_absent


def date_outlooks(grid: Grid) -> list[DateOutlook]:
    out = []
    for day in grid.future_dates:
        buckets: dict[str, list[str]] = {"yes": [], "maybe": [], "no": [], "unknown": []}
        inferred = []
        for person in grid.people:
            c = grid.cell(person, day)
            buckets[c.status or "unknown"].append(person)
            if c.inferred:
                inferred.append(person)
        out.append(DateOutlook(day, buckets["yes"], buckets["maybe"], buckets["no"],
                               buckets["unknown"], inferred, grid.roster))
    return out


def best_date(grid: Grid) -> DateOutlook | None:
    """The best workable upcoming date, or None if none works yet."""
    options = [o for o in date_outlooks(grid) if o.workable]
    # Most yes, then fewest no, fewest maybe, fewest silent, earliest.
    return min(options, key=lambda o: (-len(o.yes), len(o.no), len(o.maybe), len(o.unknown),
                                       o.date)) if options else None


def label(day: str) -> str:
    d = _date.fromisoformat(day)
    return f"{d:%a} {d:%b} {d.day}"


def _short(name: str) -> str:
    """'Hida Himeji (Josh)' -> 'Josh'; names without parentheses pass through."""
    if name.endswith(")") and "(" in name:
        return name[name.rindex("(") + 1:-1].strip() or name
    return name


def _with_note(day: str, cell: Cell) -> str:
    text = label(day)
    if cell.inferred:
        text += " (someone said this for them)"
    if cell.note:
        text += f" ({cell.note})"
    return text


def person_summary(grid: Grid, person: str) -> str:
    """'Will is available Fri Jan 8. Maybe Sat Jan 9 (son has an event).'

    Covers every upcoming date of the session being scheduled, so each reply
    says everything known about this person so far, not just their last message.
    """
    by_status: dict[str, list[str]] = {"yes": [], "maybe": [], "no": []}
    silent = []
    for day in grid.future_dates:
        cell = grid.cell(person, day)
        if cell.status:
            by_status[cell.status].append(_with_note(day, cell))
        else:
            silent.append(label(day))

    name = f"**{person}**"
    if by_status["yes"]:
        sentences = [f"{name} is available {_join(by_status['yes'])}."]
    elif by_status["maybe"]:
        sentences = [f"{name} isn't a firm yes for any date yet."]
    elif by_status["no"]:
        sentences = [f"{name} isn't available for any proposed date yet."]
    else:
        return f"{name} hasn't said anything about upcoming dates yet."
    if by_status["maybe"]:
        sentences.append(f"Maybe {_join(by_status['maybe'])}.")
    if by_status["no"]:
        sentences.append(f"Not {_join(by_status['no'])}.")
    if silent:
        sentences.append(f"No answer yet for {_join(silent)}.")
    return " ".join(sentences)


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def date_detail(grid: Grid, day: str) -> str:
    """Everyone's answer for one date, with notes. Shown when a player picks a date."""
    lines = [f"**{label(day)}**"]
    icons = {"yes": "✅", "maybe": "🤔", "no": "❌", None: "▫️"}
    for person in grid.people:
        c = grid.cell(person, day)
        answer = c.status or "no answer"
        line = f"{icons[c.status]} {person}: {answer}"
        if c.inferred:
            line += " (inferred, unconfirmed)"
        if c.note:
            line += f", {c.note}"
        lines.append(line)
    return "\n".join(lines)


def outlook_text(grid: Grid, ext: Extraction) -> str:
    """A few Discord-markdown lines: where things stand and what's blocking.

    Options, not decisions: every upcoming date is listed with its facts, and
    a date that breaks the channel's rules is flagged, never hidden or picked.
    The group decides."""
    options = date_outlooks(grid)
    title = f"**{ext.session_label[:1].upper()}{ext.session_label[1:]}**\n" \
        if ext.session_label else ""
    if not options:
        return f"{title}No upcoming dates have been proposed yet."

    lines = [title.rstrip()] if title else []
    if grid.roster.guessed:
        lines.append(f"-# Looks like {', '.join(map(_short, grid.roster.gms))} is GM. "
                     f"(GM: `/gametime role` to confirm.)")
    if _valid(ext.confirmed_date) and ext.confirmed_date >= grid.today:
        when = label(ext.confirmed_date)
        extra = f", {ext.proposed_time}" if ext.proposed_time else ""
        lines.append(f"🎲 **Game on: {when}{extra}!**")
    else:
        extra = f" (proposed: {ext.proposed_time})" if ext.proposed_time else ""
        lines.append(f"**No date yet**{extra}. Here's how each one looks:")

    for o in options:
        parts = [f"{len(o.yes)} yes"]
        if len(o.yes) > 1 and not (o.maybe or o.no or o.unknown):   # one person isn't "everyone"
            parts.insert(0, "🎉 everyone's in")
        if o.maybe:
            parts.append(f"maybe: {', '.join(map(_short, o.maybe))}")
        if o.no:
            parts.append(f"no: {', '.join(map(_short, o.no))}")
        if o.unknown:
            parts.append(f"no answer: {', '.join(map(_short, o.unknown))}")
        if o.inferred:
            parts.append(f"{len(o.inferred)} unconfirmed")
        if o.gm_problem:
            parts.append(f"⚠️ GM {', '.join(map(_short, o.gms_out))} out")
        elif o.roster.gms and all(g in o.yes for g in o.roster.gms):
            parts.append("🎲 GM in")
        if len(o.players_out) > o.roster.max_absent:
            parts.append(f"⚠️ {len(o.players_out)} players out "
                         f"(this group plans for at most {o.roster.max_absent})")
        lines.append(f"- {label(o.date)}: " + " · ".join(parts))

    if ext.open_question:
        lines.append(waiting_on(ext.open_question))
    return "\n".join(lines)


def waiting_on(question: str) -> str:
    """The model often starts its open question with "Waiting on" already."""
    return question if question.lower().startswith("waiting on") else f"Waiting on: {question}"
