"""Wins-log and leaderboard persistence."""

import json
from pathlib import Path

from game_logic import render_leaderboard

README_PATH = Path(__file__).resolve().parent / "README.md"


def load_wins(path):
    if not path.exists():
        return {"winners": []}
    return json.loads(path.read_text())


def already_crowned(data, target_day):
    """True if this game's wins log already has an entry for target_day.

    The wins file is only written after the role changes succeed, so a
    recorded day is a crowned day. Used to make re-runs idempotent: a
    late scheduled run re-crowning a day a manual run already crowned
    must not append duplicate winners or announce twice.
    """
    day = target_day.isoformat()
    return any(entry["date"] == day for entry in data["winners"])


def save_wins(data, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def previous_holder_ids(data):
    """User IDs currently holding the role, from the most recent crowned day.

    The bot is the only thing that assigns this role, so the last day's
    winners are its holders. This deliberately avoids guild.chunk(), which
    waits for Discord to send the full member list and can hang forever
    when the Server Members intent is off in the Developer Portal.
    """
    if not data["winners"]:
        return set()
    latest = max(entry["date"] for entry in data["winners"])
    return {entry["user_id"] for entry in data["winners"] if entry["date"] == latest}


def update_readme(data, through, start_marker, end_marker):
    """Refresh a leaderboard table in README.md, if the markers exist."""
    if not README_PATH.exists():
        return False
    text = README_PATH.read_text()
    if start_marker not in text or end_marker not in text:
        return False
    start = text.index(start_marker) + len(start_marker)
    end = text.index(end_marker)
    new_text = (
        text[:start] + "\n" + render_leaderboard(data, through) + "\n" + text[end:]
    )
    README_PATH.write_text(new_text)
    return True
