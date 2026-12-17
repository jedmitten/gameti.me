"""Score the bot's chat extraction against a hand-checked transcript.

    python -m evals.bot_extraction [--runs 3]

Reads data/eval/scheduling.json (messages) and data/eval/expected.json (the
right answers). Both stay out of git: they hold real names and chat. Each run
is one real model call, so it costs money: about $0.05 per run on Claude.
"""
import argparse
import asyncio
import json
from datetime import date
from pathlib import Path

from bot.extract import ClaudeExtractor
from bot.grid import best_date, build_grid
from bot.models import ChatMessage

DATA = Path("data/eval")


def load():
    raw = json.loads((DATA / "scheduling.json").read_text())
    messages = [ChatMessage(m["id"], m["author"], m["timestamp"], m["content"], m["reply_to"])
                for m in raw if not m["bot"] and m["content"].strip()]
    return messages, json.loads((DATA / "expected.json").read_text())


def score(ext, expected, today: date) -> list[str]:
    """Every way this extraction differs from the expected answers."""
    misses = []
    grid = build_grid(ext, [], today)
    for key, want in expected["cells"].items():
        person, day = key.split("|")
        got = grid.cell(person, day).status
        if got != want:
            misses.append(f"{person} on {day}: wanted {want}, got {got}")
    for person in expected["required_people"]:
        if person not in ext.required_people:
            misses.append(f"{person} should be required, got {ext.required_people}")
    best = best_date(grid)
    if not best or best.date not in expected["best_date_in"]:
        misses.append(f"best date {best and best.date} not in {expected['best_date_in']}")
    if expected["open_question_mentions"] not in ext.open_question:
        misses.append(f"open question doesn't name {expected['open_question_mentions']}: "
                      f"{ext.open_question!r}")
    return misses


async def main(runs: int) -> None:
    messages, expected = load()
    today = date.fromisoformat(expected["today"])
    extractor = ClaudeExtractor()
    checks = len(expected["cells"]) + len(expected["required_people"]) + 2
    for i in range(runs):
        ext = await extractor(messages, today, "scheduling")
        misses = score(ext, expected, today)
        print(f"run {i + 1}: {checks - len(misses)}/{checks}")
        for miss in misses:
            print(f"  - {miss}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    asyncio.run(main(parser.parse_args().runs))
