"""Discord entry point: `python -m bot.main`.

In a watched channel, once the chat goes quiet for a moment, the bot:
  1. re-reads the channel and works out which session is being scheduled,
  2. reacts 📅 to each message that gave someone's availability,
  3. edits one pinned status message (outlook text, grid image, date picker,
     and a "My answers" button that shows "<you> are available ...").

/gametime next posts the same text, image and controls on demand. Picking a
date shows everyone's answer for it, with buttons to set your own.
"""
import asyncio
import io
import logging
import os
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import discord
from discord import app_commands

from bot.extract import ClaudeExtractor, ExtractionRefused
from bot.grid import Grid, build_grid, date_detail, label, outlook_text, person_summary
from bot.models import ChatMessage, Extraction, Override, Roster
from bot.render import render_png
from bot.store import Store

log = logging.getLogger("gametime.bot")


def _load_dotenv(path: str = ".env") -> None:
    """KEY=VALUE lines from .env, so `python -m bot.main` works locally.
    Real environment variables win; Docker passes them in directly."""
    if not Path(path).exists():
        return
    for line in Path(path).read_text().splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


if __name__ == "__main__":   # only when run as `python -m bot.main`, never on import (tests)
    _load_dotenv()

TZ = ZoneInfo(os.environ.get("GAMETIME_TZ", "America/Los_Angeles"))
DEBOUNCE_SECONDS = int(os.environ.get("GAMETIME_DEBOUNCE_SECONDS", "20"))
HISTORY_LIMIT = int(os.environ.get("GAMETIME_HISTORY_LIMIT", "300"))
DB_PATH = os.environ.get("GAMETIME_BOT_DB", "data/bot.sqlite")
DAY_CHECK_SECONDS = 15 * 60

PICK_DATE = "gt:pick"   # select menu: value is YYYY-MM-DD
SET_PREFIX = "gt:set:"  # button: gt:set:<YYYY-MM-DD>:<yes|maybe|no>
MY_ANSWERS = "gt:me"    # button: your own "is available ..." summary

REACTION = "📅"         # marks each message that gave someone's availability
_DAY_FORMATS = ("%b %d", "%B %d", "%m/%d")

FAILED = "I couldn't read this channel's schedule just now. Try again in a minute."

EMPTY = Extraction(session_label="", last_session_date="", people=[], candidate_dates=[],
                   answers=[], confirmed_date="", proposed_time="", open_question="")


def today():
    return datetime.now(TZ).date()


def parse_day(text: str, today: date) -> date:
    """'2027-01-09', 'Jan 9', 'january 9' or '1/9'. A date without a year is
    the next one on or after today. Raises ValueError otherwise."""
    text = text.strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _DAY_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        candidate = date(today.year, parsed.month, parsed.day)
        return candidate if candidate >= today else date(today.year + 1, parsed.month, parsed.day)
    raise ValueError(f"Couldn't read {text!r} as a date. Try 'Jan 9' or 2027-01-09.")


def reaction_targets(ext: Extraction, grid: Grid) -> set[str]:
    """Message ids cited by an answer on an upcoming date: these get 📅. A
    message that speaks for others ("everyone but Will can do either day") counts too."""
    upcoming = set(grid.future_dates)
    return {a.message_id for a in ext.answers if a.date in upcoming}


class ChannelRead:
    """One pass over a channel: the extraction plus what Discord told us."""
    def __init__(self, ext: Extraction, raw: list[discord.Message]):
        self.ext = ext
        self.raw = raw
        # user id -> current display name, so saved answers follow nickname changes
        self.names = {str(m.author.id): m.author.display_name for m in raw}


class GameTimeBot(discord.Client):
    def __init__(self, store: Store, extractor):
        intents = discord.Intents.default()
        intents.message_content = True  # privileged: enable it in the Developer Portal
        super().__init__(intents=intents)
        self.store = store
        self.extractor = extractor   # async (messages, today, channel_name) -> Extraction
        self.tree = app_commands.CommandTree(self)
        self.tree.add_command(commands(self))
        self._pending: dict[int, asyncio.Task] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._day = None

    async def setup_hook(self) -> None:
        await self.tree.sync()
        self.loop.create_task(self._watch_the_date())

    async def on_ready(self) -> None:
        log.info("Logged in as %s; watching %d channel(s)", self.user, len(self.store.watched()))
        for channel_id in self.store.watched():
            self.schedule_update(int(channel_id), delay=0)

    async def _watch_the_date(self) -> None:
        """When the day changes, re-read every watched channel: a session that
        was played yesterday means the group is scheduling the next one."""
        while True:
            if self._day and self._day != today():
                for channel_id in self.store.watched():
                    self.schedule_update(int(channel_id), delay=0)
            self._day = today()
            await asyncio.sleep(DAY_CHECK_SECONDS)

    # ── live updates ──────────────────────────────────────────────────────
    def schedule_update(self, channel_id: int, delay: int = DEBOUNCE_SECONDS) -> None:
        """Wait for the chat to go quiet, then refresh. Each new event restarts the wait."""
        if str(channel_id) not in self.store.watched():
            return
        if task := self._pending.get(channel_id):
            task.cancel()

        async def later():
            await asyncio.sleep(delay)
            try:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                await self.update_channel(channel)
            except ExtractionRefused as e:
                log.warning("Extraction declined in %s: %s", channel_id, e)
            except Exception:
                log.exception("Refresh failed in %s", channel_id)

        self._pending[channel_id] = asyncio.create_task(later())

    async def on_message(self, message: discord.Message) -> None:
        if not message.author.bot:
            self.schedule_update(message.channel.id)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        # The bot edits its own status message on every refresh; reacting to
        # that edit would refresh forever.
        if not payload.message.author.bot:
            self.schedule_update(payload.channel_id)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        self.schedule_update(payload.channel_id)

    async def update_channel(self, channel) -> None:
        read = await self.read_channel(channel)
        grid = self.grid(channel.id, read)
        await self.mark_reactions(read, grid)
        await self.update_status(channel, read.ext, grid)

    async def mark_reactions(self, read: ChannelRead, grid: Grid) -> None:
        """📅 on every message that gave availability for an upcoming date, and
        only those. Adding a reaction twice does nothing, so this is safe to
        repeat, and old messages get marked too."""
        targets = reaction_targets(read.ext, grid)
        for m in read.raw:
            mine = any(r.me and str(r.emoji) == REACTION for r in m.reactions)
            wanted = str(m.id) in targets
            try:
                if wanted and not mine:
                    await m.add_reaction(REACTION)
                elif mine and not wanted:
                    await m.remove_reaction(REACTION, self.user)
            except discord.NotFound:
                pass  # deleted before we got to it
            except discord.Forbidden:
                log.warning("Missing Add Reactions permission in %s", m.channel.id)
                return

    async def update_status(self, channel, ext: Extraction, grid: Grid) -> None:
        content, file, view = self.render(ext, grid)
        message_id = self.store.watched().get(str(channel.id), "")
        if message_id:
            try:
                msg = await channel.fetch_message(int(message_id))
                await msg.edit(content=content, attachments=[file] if file else [], view=view)
                return
            except discord.NotFound:
                pass  # someone deleted it; post a fresh one
        msg = await channel.send(content=content, view=view, **({"file": file} if file else {}))
        self.store.set_status_message(str(channel.id), str(msg.id))
        try:
            await msg.pin(reason="GameTime live schedule")
        except discord.HTTPException:
            pass  # pinning needs Pin Messages; the message still works unpinned

    # ── the core read ─────────────────────────────────────────────────────
    async def read_channel(self, channel) -> ChannelRead:
        """Extract availability, reusing the cached result when nothing new was
        said and the day hasn't changed."""
        lock = self._locks.setdefault(channel.id, asyncio.Lock())
        async with lock:
            raw = [m async for m in channel.history(limit=HISTORY_LIMIT)
                   if not m.author.bot and m.content.strip()]
            raw.reverse()
            if not raw:
                return ChannelRead(EMPTY, [])
            day = today()
            names = {str(m.author.id): m.author.display_name for m in raw}
            gms = self.store.roster(str(channel.id), names).gms
            # A roster change re-reads too: the model is told who the GMs are.
            key = f"{day}:{raw[-1].id}:{len(raw)}:{_edit_stamp(raw)}:{','.join(gms)}"
            cached = self.store.extraction(str(channel.id))
            if cached and cached[0] == key:
                return ChannelRead(cached[1], raw)
            ext = await self.extractor([_flatten(m) for m in raw], day,
                                       getattr(channel, "name", ""), gms)
            self.store.save_extraction(str(channel.id), key, ext)
            return ChannelRead(ext, raw)

    def grid(self, channel_id: int, read: ChannelRead) -> Grid:
        overrides = [replace(o, person=read.names.get(o.user_id, o.person))
                     for o in self.store.overrides(str(channel_id))]
        roster = self.store.roster(str(channel_id), read.names)
        return build_grid(read.ext, overrides, today(), roster)

    def render(self, ext: Extraction, grid: Grid) -> tuple[str, discord.File | None, discord.ui.View | None]:
        stamp = datetime.now(TZ).strftime("%b %-d, %-I:%M %p")
        content = (f"{outlook_text(grid, ext)}\n-# Updated {stamp}. "
                   f"Just chat normally, I'll keep this up to date. Or pick a date below.")
        png = render_png(grid) if grid.people and grid.dates else None
        file = discord.File(io.BytesIO(png), filename="gametime.png") if png else None
        return content[:2000], file, status_controls(grid)

    # ── interactive components ────────────────────────────────────────────
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        """Handle the date picker and buttons by custom_id, so they keep
        working on old messages after a restart."""
        if interaction.type != discord.InteractionType.component:
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        if custom_id == PICK_DATE:
            day = interaction.data["values"][0]
            await interaction.response.defer(ephemeral=True, thinking=True)
            grid = await self._grid_or_say_sorry(interaction)
            if grid:
                await interaction.followup.send(date_detail(grid, day), view=answer_buttons(day),
                                                ephemeral=True)
        elif custom_id == MY_ANSWERS:
            await interaction.response.defer(ephemeral=True, thinking=True)
            grid = await self._grid_or_say_sorry(interaction)
            if grid:
                await interaction.followup.send(
                    person_summary(grid, interaction.user.display_name), ephemeral=True)
        elif custom_id.startswith(SET_PREFIX):
            day, status = custom_id[len(SET_PREFIX):].split(":")
            await self.set_answer(interaction, day, status, "")

    async def _grid_or_say_sorry(self, interaction: discord.Interaction) -> Grid | None:
        """Read the channel for an already-deferred interaction. On failure,
        tell the person instead of leaving Discord's "thinking..." forever."""
        try:
            read = await self.read_channel(interaction.channel)
            return self.grid(interaction.channel.id, read)
        except Exception:
            log.exception("Read failed for an interaction in %s", interaction.channel_id)
            await interaction.followup.send(FAILED, ephemeral=True)
            return None

    async def set_answer(self, interaction: discord.Interaction, day: str, status: str,
                         note: str) -> None:
        # Defer first: reading the channel can mean a model call, and Discord
        # drops interactions not answered within 3 seconds.
        await interaction.response.defer(ephemeral=True, thinking=True)
        user = interaction.user
        channel_id = interaction.channel.id
        self.store.set_override(str(channel_id), Override(
            user.display_name, day, status, note, user_id=str(user.id)))
        self.schedule_update(channel_id, delay=0)
        grid = await self._grid_or_say_sorry(interaction)
        if grid:
            await interaction.followup.send(
                f"Got it! {person_summary(grid, user.display_name)}", ephemeral=True)


def status_controls(grid: Grid) -> discord.ui.View | None:
    """A date picker and a "My answers" button, or None with no upcoming dates."""
    days = grid.future_dates[:25]  # Discord's limit for one select menu
    if not days:
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Select(
        custom_id=PICK_DATE, row=0,
        placeholder="📅 Pick a date to see who's in, or answer",
        options=[discord.SelectOption(label=label(d), value=d) for d in days],
    ))
    view.add_item(discord.ui.Button(label="My answers", emoji=REACTION, row=1,
                                    style=discord.ButtonStyle.secondary, custom_id=MY_ANSWERS))
    return view


def answer_buttons(day: str) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    for status, text, style in (("yes", "✅ I'm in", discord.ButtonStyle.success),
                                ("maybe", "🤔 Maybe", discord.ButtonStyle.secondary),
                                ("no", "❌ Can't", discord.ButtonStyle.danger)):
        view.add_item(discord.ui.Button(label=text, style=style,
                                        custom_id=f"{SET_PREFIX}{day}:{status}"))
    return view


def can_manage_roster(store: Store, channel_id: str, interaction: discord.Interaction) -> bool:
    """A registered GM, anyone with Manage Channels, or anyone at all while
    no GM is registered yet (so a new game can set itself up)."""
    gm_ids = {user_id for user_id, _, role in store.roles(channel_id) if role == "gm"}
    if not gm_ids or str(interaction.user.id) in gm_ids:
        return True
    perms = getattr(interaction, "permissions", None)
    return bool(perms and perms.manage_channels)


def roster_text(roster: Roster) -> str:
    gms = ", ".join(roster.gms) or "none registered"
    players = ", ".join(roster.players) or "none registered (anyone who answers counts)"
    # Flags, not verdicts: the group still picks the date.
    gm = "a GM can't make it" if roster.gms_needed == "all" else "no GM can make it"
    n = roster.max_absent
    players_out = ("any player can't" if n == 0
                   else f"more than {n} player{'s' if n > 1 else ''} can't")
    return (f"**GM{'s' if len(roster.gms) > 1 else ''}:** {gms}\n**Players:** {players}\n"
            f"I'll flag dates where {gm} or {players_out}.")


def _flatten(m: discord.Message) -> ChatMessage:
    return ChatMessage(
        id=str(m.id),
        author=m.author.display_name,
        timestamp=m.created_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M %a"),
        content=m.clean_content,   # "<@1234>" becomes "@Will", so the model sees names
        reply_to=str(m.reference.message_id) if m.reference and m.reference.message_id else "",
    )


def _edit_stamp(messages: list[discord.Message]) -> str:
    latest = max((m.edited_at for m in messages if m.edited_at), default=None)
    return latest.isoformat() if latest else ""


def commands(bot: GameTimeBot) -> app_commands.Group:
    group = app_commands.Group(name="gametime", description="Who can make the next game")

    async def day_or_reply(interaction: discord.Interaction, day: str) -> date | None:
        """The parsed day, or None after telling the user why it didn't parse."""
        try:
            return parse_day(day, today())
        except ValueError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return None

    async def may_manage_or_reply(interaction: discord.Interaction) -> bool:
        if can_manage_roster(bot.store, str(interaction.channel.id), interaction):
            return True
        await interaction.response.send_message(
            "Only this game's GMs, or someone with Manage Channels, can change the roster "
            "and rules.", ephemeral=True)
        return False

    @group.command(name="next", description="Next session: availability as text, a calendar "
                                            "image, and a date picker")
    @app_commands.describe(private="Only you see it")
    async def next_session(interaction: discord.Interaction, private: bool = False):
        await interaction.response.defer(ephemeral=private, thinking=True)
        try:
            read = await bot.read_channel(interaction.channel)
        except Exception:
            log.exception("/gametime next failed in %s", interaction.channel_id)
            await interaction.followup.send(FAILED, ephemeral=True)
            return
        content, file, view = bot.render(read.ext, bot.grid(interaction.channel.id, read))
        kwargs = {k: v for k, v in (("file", file), ("view", view)) if v}
        await interaction.followup.send(content, ephemeral=private, **kwargs)

    @group.command(name="watch", description="Track availability in this channel and keep a "
                                             "live grid")
    async def watch(interaction: discord.Interaction):
        bot.store.watch(str(interaction.guild_id), str(interaction.channel.id))
        # Public on purpose: everyone whose messages get read should see this.
        await interaction.response.send_message(
            f"Watching this channel. I read its last {HISTORY_LIMIT} messages with "
            f"{getattr(bot.extractor, 'name', 'a language model')} to work out who can make "
            f"which date. I'll react {REACTION} to messages I counted and keep a pinned grid "
            f"up to date. `/gametime unwatch` stops it.")
        bot.schedule_update(interaction.channel.id, delay=0)

    @group.command(name="unwatch", description="Stop replying and updating in this channel")
    async def unwatch(interaction: discord.Interaction):
        bot.store.unwatch(str(interaction.channel.id))
        await interaction.response.send_message("Stopped watching this channel.", ephemeral=True)

    @group.command(name="set", description="Set your own answer for a date (beats anything inferred)")
    @app_commands.describe(day="e.g. Jan 9 or 2027-01-09", note="Optional, e.g. 'can stay till 10'")
    @app_commands.choices(answer=[app_commands.Choice(name=s.title(), value=s)
                                  for s in ("yes", "maybe", "no")])
    async def set_cmd(interaction: discord.Interaction, day: str,
                      answer: app_commands.Choice[str], note: str = ""):
        if d := await day_or_reply(interaction, day):
            await bot.set_answer(interaction, d.isoformat(), answer.value, note)

    @group.command(name="role", description="Register someone as GM or player for this "
                                            "channel's game, or take them off")
    @app_commands.describe(member="Who", role="gm, player, or none to remove them")
    @app_commands.choices(role=[app_commands.Choice(name="GM", value="gm"),
                                app_commands.Choice(name="Player", value="player"),
                                app_commands.Choice(name="None (remove)", value="none")])
    async def role_cmd(interaction: discord.Interaction, member: discord.Member,
                       role: app_commands.Choice[str]):
        if not await may_manage_or_reply(interaction):
            return
        channel_id = str(interaction.channel.id)
        value = None if role.value == "none" else role.value
        bot.store.set_role(channel_id, str(member.id), member.display_name, value)
        # Public: the table should see who's on the roster.
        await interaction.response.send_message(roster_text(bot.store.roster(channel_id)))
        bot.schedule_update(interaction.channel.id, delay=0)

    @group.command(name="roster", description="Show this channel's GMs, players and rules")
    async def roster_cmd(interaction: discord.Interaction):
        await interaction.response.send_message(
            roster_text(bot.store.roster(str(interaction.channel.id))), ephemeral=True)

    @group.command(name="rules", description="When does a date work for this game?")
    @app_commands.describe(gms_needed="all: every GM must be there. any: one GM is enough "
                                      "(co-GMs)",
                           max_absent="How many players can miss and the game still runs")
    @app_commands.choices(gms_needed=[app_commands.Choice(name="All GMs", value="all"),
                                      app_commands.Choice(name="Any one GM", value="any")])
    async def rules_cmd(interaction: discord.Interaction,
                        gms_needed: app_commands.Choice[str] | None = None,
                        max_absent: app_commands.Range[int, 0, 20] | None = None):
        if not await may_manage_or_reply(interaction):
            return
        channel_id = str(interaction.channel.id)
        bot.store.set_rules(channel_id, gms_needed.value if gms_needed else None, max_absent)
        await interaction.response.send_message(roster_text(bot.store.roster(channel_id)))
        bot.schedule_update(interaction.channel.id, delay=0)

    @group.command(name="clear", description="Remove your own answer for a date")
    async def clear(interaction: discord.Interaction, day: str):
        if not (d := await day_or_reply(interaction, day)):
            return
        bot.store.clear_override(str(interaction.channel.id), str(interaction.user.id),
                                 d.isoformat())
        await interaction.response.send_message("Cleared.", ephemeral=True)
        bot.schedule_update(interaction.channel.id, delay=0)

    return group


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        raise SystemExit("Set DISCORD_TOKEN (Discord Developer Portal > your app > Bot > Token).")
    bot = GameTimeBot(Store(DB_PATH), ClaudeExtractor())
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
