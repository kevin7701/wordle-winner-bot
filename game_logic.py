"""Game definitions, scoring rules, and game-specific presentation."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
EASTERN = ZoneInfo("America/New_York")
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

DEFAULT_WORDLE_ROLE_NAME = "Wordle Winner"
DEFAULT_CONNECTIONS_ROLE_NAME = "Connections Connoisseur"
DEFAULT_KRILLION_ROLE_NAME = "Krillion King"
PUZZLE_LOOKBACK = timedelta(hours=24)
# Puzzle #153 was released on 14 December Pacific, the 15 December Eastern day.
KRILLION_REFERENCE_DAY = date(2026, 12, 15)
KRILLION_REFERENCE_NUMBER = 153

WORDLE_RE = re.compile(r"Wordle\s+([\d,]+)\s+([1-6X])/6\*?")
CONNECTIONS_HEADER_RE = re.compile(
    r"^Connections[ \t]*\nPuzzle[ \t]*#[ \t]*([\d,]+)[ \t]*$", re.MULTILINE
)
CONNECTIONS_SQUARES = "🟨🟩🟦🟪"
KRILLION_RE = re.compile(
    r"^Krillion[ \t]+#([\d,]+)(?:[ \t]+🦐)?[ \t]*\r?\n[ \t]*([\d,]+)[ \t]*$",
    re.MULTILINE,
)

LEADERBOARD_START = "<!-- LEADERBOARD:START -->"
LEADERBOARD_END = "<!-- LEADERBOARD:END -->"
CONNECTIONS_LEADERBOARD_START = "<!-- CONNECTIONS_LEADERBOARD:START -->"
CONNECTIONS_LEADERBOARD_END = "<!-- CONNECTIONS_LEADERBOARD:END -->"
KRILLION_LEADERBOARD_START = "<!-- KRILLION_LEADERBOARD:START -->"
KRILLION_LEADERBOARD_END = "<!-- KRILLION_LEADERBOARD:END -->"


def parse_wordle(text):
    """Return (puzzle_number, score) for a Wordle share, or None.

    Score is the guess count, with a failed puzzle (X/6) counting as 7.
    """
    match = WORDLE_RE.search(text or "")
    if not match:
        return None
    puzzle = int(match.group(1).replace(",", ""))
    result = match.group(2)
    return puzzle, 7 if result == "X" else int(result)


def parse_connections(text):
    """Return (puzzle_number, guesses) for a Connections share, or None.

    Guesses is the number of rows in the share: 4 is a perfect solve, 8 is
    a failure (4 mistakes plus the groups the game reveals). Rows must be
    consecutive lines of exactly 4 colored squares right after the header.
    """
    if not text:
        return None
    match = CONNECTIONS_HEADER_RE.search(text)
    if not match:
        return None
    puzzle = int(match.group(1).replace(",", ""))
    rows = []
    for line in text[match.end() :].lstrip("\r\n").splitlines():
        stripped = line.strip()
        if len(stripped) == 4 and all(ch in CONNECTIONS_SQUARES for ch in stripped):
            rows.append(stripped)
        else:
            break
    if not 4 <= len(rows) <= 8:
        return None
    return puzzle, len(rows)


def parse_krillion(text):
    """Return (puzzle_number, score) for a Krillion share, or None."""
    match = KRILLION_RE.search(text or "")
    if not match:
        return None
    puzzle = int(match.group(1).replace(",", ""))
    score = int(match.group(2).replace(",", ""))
    return puzzle, score


def expected_puzzle_number(day):
    """Wordle #0 was 19 June 2021; the number increments daily."""
    return (day - date(2021, 6, 19)).days


def expected_connections_number(day):
    """Connections #1 was 12 June 2023; the number increments daily."""
    return (day - date(2023, 6, 12)).days + 1


def expected_krillion_number(day):
    """Krillion #153 (released 14 December Pacific) is for 15 December Eastern."""
    return KRILLION_REFERENCE_NUMBER + (day - KRILLION_REFERENCE_DAY).days


def day_bounds(day, tz=PACIFIC):
    """Start (inclusive) and end (exclusive) of a timezone-aware day."""
    start = datetime.combine(day, time.min, tzinfo=tz)
    return start, start + timedelta(days=1)


def game_search_start(game, start):
    """Start of the message window for a game."""
    if game.expected_number is not None:
        return (
            start.astimezone(timezone.utc) - PUZZLE_LOOKBACK
        ).astimezone(game.timezone)
    return start


def game_message_in_window(game, created_at, start, end):
    """Whether a message falls in this game's search window."""
    return game_search_start(game, start) <= created_at < end


def choose_puzzle(puzzles, expected):
    """The day's puzzle number: the expected one if anyone posted it,
    or the highest number seen for games without a known puzzle calendar.

    Games without a known puzzle-number calendar pass expected=None.
    """
    if expected is not None:
        return expected if expected in puzzles else None
    return max(puzzles)


def puzzle_matches_day(game, puzzle, day):
    """Whether a puzzle number matches the target day when its calendar is known."""
    if game.expected_number is None:
        return True
    return puzzle == game.expected_number(day)


def is_better_score(candidate, incumbent, higher_is_better=False):
    """Return whether candidate should replace incumbent for this game."""
    return candidate > incumbent if higher_is_better else candidate < incumbent


def pick_winners(day_results, higher_is_better=False):
    """(best score, [(user_id, message)]) for one day's results.

    day_results maps user_id -> (score, message). Everyone tied at the
    winning score wins.
    """
    scores = (score for score, _ in day_results.values())
    best = max(scores) if higher_is_better else min(scores)
    winners = [
        (user_id, message)
        for user_id, (score, message) in day_results.items()
        if score == best
    ]
    return best, winners


def standings(data):
    """All-time win counts as [(user_id, wins, display_name)], best first."""
    counts = {}
    names = {}
    for entry in data["winners"]:
        user_id = str(entry["user_id"])
        counts[user_id] = counts.get(user_id, 0) + 1
        names[user_id] = entry.get("display_name", user_id)
    return sorted(
        ((user_id, wins, names[user_id]) for user_id, wins in counts.items()),
        key=lambda item: (-item[1], item[2].lower()),
    )


def current_streak(data, user_id, through):
    """Consecutive winning days ending on `through` (a date)."""
    won_days = {
        entry["date"]
        for entry in data["winners"]
        if str(entry["user_id"]) == str(user_id)
    }
    streak = 0
    day = through
    while day.isoformat() in won_days:
        streak += 1
        day -= timedelta(days=1)
    return streak


def render_leaderboard(data, through):
    rows = standings(data)
    if not rows:
        return "_No winners yet._"
    lines = [
        "| Player | Wins | Current streak |",
        "| --- | ---: | ---: |",
    ]
    for user_id, wins, name in rows[:10]:
        lines.append(f"| {name} | {wins} | {current_streak(data, user_id, through)} |")
    return "\n".join(lines)


def format_standings(data, limit=5):
    lines = []
    for _, wins, name in standings(data)[:limit]:
        word = "win" if wins == 1 else "wins"
        lines.append(f"- {name}: {wins} {word}")
    return "\n".join(lines)


def wordle_section(target_day, info):
    winners, best, data = info["winners"], info["best"], info["data"]
    mentions = ", ".join(message.author.mention for _, message in winners)
    if len(winners) == 1:
        headline = f"{mentions} takes the crown with {best}/6!"
    else:
        headline = (
            f"{mentions} share the crown with {best}/6! "
            "(Tied scores share the role.)"
        )
    return (
        f"🏆 **Wordle Winner, {target_day:%B %d, %Y}**\n"
        f"{headline}\n\n"
        f"**All-time standings**\n{format_standings(data)}"
    )


def connections_section(target_day, info):
    winners, best, data = info["winners"], info["best"], info["data"]
    mentions = ", ".join(message.author.mention for _, message in winners)
    if len(winners) == 1:
        headline = f"{mentions} takes the crown with {best} guesses!"
    else:
        headline = (
            f"{mentions} share the crown with {best} guesses! "
            "(Tied scores share the role.)"
        )
    if best == 8:
        headline += " (Nobody solved it today.)"
    return (
        f"🧩 **Connections, {target_day:%B %d, %Y}**\n"
        f"{headline}\n\n"
        f"**All-time standings**\n{format_standings(data)}"
    )


def krillion_section(target_day, info):
    winners, best, data = info["winners"], info["best"], info["data"]
    mentions = ", ".join(message.author.mention for _, message in winners)
    if len(winners) == 1:
        headline = f"{mentions} takes the crown with {best} points!"
    else:
        headline = (
            f"{mentions} share the crown with {best} points! "
            "(Tied scores share the role.)"
        )
    return (
        f"🦐 **Krillion, {target_day:%B %d, %Y}**\n"
        f"{headline}\n\n"
        f"**All-time standings**\n{format_standings(data)}"
    )


@dataclass
class Game:
    """Everything that differs between games."""

    key: str
    name: str
    parse: Callable[[str], tuple[int, int] | None]
    expected_number: Callable[[date], int] | None
    role_id_env: str
    role_name_env: str
    default_role_name: str
    wins_path: Path
    leaderboard_markers: tuple[str, str]
    score_field: str
    section: Callable[[date, dict], str]
    high_score_wins: bool = False
    timezone: ZoneInfo = PACIFIC


GAMES = [
    Game(
        key="wordle",
        name="Wordle",
        parse=parse_wordle,
        expected_number=expected_puzzle_number,
        role_id_env="WORDLE_ROLE_ID",
        role_name_env="WORDLE_ROLE_NAME",
        default_role_name=DEFAULT_WORDLE_ROLE_NAME,
        wins_path=DATA_DIR / "wordle-wins.json",
        leaderboard_markers=(LEADERBOARD_START, LEADERBOARD_END),
        score_field="score",
        section=wordle_section,
    ),
    Game(
        key="connections",
        name="Connections",
        parse=parse_connections,
        expected_number=expected_connections_number,
        role_id_env="CONNECTIONS_ROLE_ID",
        role_name_env="CONNECTIONS_ROLE_NAME",
        default_role_name=DEFAULT_CONNECTIONS_ROLE_NAME,
        wins_path=DATA_DIR / "connections-wins.json",
        leaderboard_markers=(
            CONNECTIONS_LEADERBOARD_START,
            CONNECTIONS_LEADERBOARD_END,
        ),
        score_field="guesses",
        section=connections_section,
    ),
    Game(
        key="krillion",
        name="Krillion",
        parse=parse_krillion,
        expected_number=expected_krillion_number,
        role_id_env="KRILLION_ROLE_ID",
        role_name_env="KRILLION_ROLE_NAME",
        default_role_name=DEFAULT_KRILLION_ROLE_NAME,
        wins_path=DATA_DIR / "krillion-wins.json",
        leaderboard_markers=(
            KRILLION_LEADERBOARD_START,
            KRILLION_LEADERBOARD_END,
        ),
        score_field="score",
        section=krillion_section,
        high_score_wins=True,
        timezone=EASTERN,
    ),
]

GAME_KEYS = [game.key for game in GAMES]


def record_result(results, game, message, puzzle, score):
    """Keep the player's best score for a puzzle and log every parsed share."""
    key = (puzzle, message.author.id)
    previous = results.get(key)
    keep_result = previous is None or is_better_score(
        score, previous[0], game.high_score_wins
    )
    if keep_result:
        results[key] = (score, message)

    if previous is None:
        status = "kept as player's best"
    elif keep_result:
        status = f"replaced previous personal best score={previous[0]}"
    else:
        status = f"ignored; personal best remains score={previous[0]}"

    puzzle_results = {
        user_id: (result_score, result_message)
        for (result_puzzle, user_id), (result_score, result_message) in results.items()
        if result_puzzle == puzzle
    }
    current_best, leaders = pick_winners(
        puzzle_results, higher_is_better=game.high_score_wins
    )
    leader_names = ", ".join(
        leader.author.display_name for _, leader in leaders
    )
    if score == current_best:
        status += (
            f"; current best for puzzle #{puzzle} is {current_best} "
            f"(leader(s): {leader_names})"
        )
    else:
        status += (
            f"; not current best; current best for puzzle #{puzzle} is "
            f"{current_best} (leader(s): {leader_names})"
        )
    print(
        f"Found {game.name} result: {message.author.display_name} "
        f"(ID {message.author.id}), puzzle #{puzzle}, score={score}; {status}."
    )


def games_to_run(games):
    """Set of game keys to run for a --games value."""
    if games in GAME_KEYS:
        return {games}
    return set(GAME_KEYS)
