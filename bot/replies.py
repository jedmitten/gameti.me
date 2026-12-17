"""Decide which chat messages get the 📅 reaction: the ones that gave
someone's availability for an upcoming date of the session being scheduled."""
from bot.grid import Grid
from bot.models import Extraction

REACTION = "📅"


def reaction_targets(ext: Extraction, grid: Grid) -> set[str]:
    """Message ids cited by an answer on an upcoming date. A message that
    speaks for others ("everyone but Will can do either day") counts too."""
    upcoming = set(grid.future_dates)
    return {a.message_id for a in ext.answers if a.date in upcoming}
