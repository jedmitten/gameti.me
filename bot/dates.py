"""Parse the date a player types into /gametime set."""
from datetime import date, datetime

_FORMATS = ("%b %d", "%B %d", "%m/%d")


def parse_day(text: str, today: date) -> date:
    """'2027-01-09', 'Jan 9', 'january 9' or '1/9'. A date without a year is
    the next one on or after today. Raises ValueError otherwise."""
    text = text.strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    for fmt in _FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        candidate = date(today.year, parsed.month, parsed.day)
        if candidate < today:
            candidate = date(today.year + 1, parsed.month, parsed.day)
        return candidate
    raise ValueError(f"Couldn't read {text!r} as a date. Try 'Jan 9' or 2027-01-09.")
