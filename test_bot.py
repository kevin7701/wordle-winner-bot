"""Tests for game logic and persistence. No Discord connection needed.

Run: python test_bot.py (needs discord.py and python-dotenv installed).
"""

from contextlib import redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from io import StringIO
from types import SimpleNamespace

from game_logic import (
    EASTERN,
    GAMES,
    PACIFIC,
    choose_puzzle,
    day_bounds,
    expected_puzzle_number,
    game_message_in_window,
    game_search_start,
    games_to_run,
    is_better_score,
    parse_connections,
    parse_krillion,
    parse_wordle,
    pick_winners,
    puzzle_matches_day,
    record_result,
)
from storage import already_crowned


def test_parse_wordle():
    assert parse_wordle("Wordle 1,234 3/6") == (1234, 3)
    assert parse_wordle("Wordle 987 X/6*") == (987, 7)
    assert parse_wordle("Wordle 100 6/6") == (100, 6)
    assert parse_wordle("Wordle 1,234 1/6") == (1234, 1)
    assert parse_wordle("just chatting, no score") is None
    assert parse_wordle("") is None
    # Share with commentary around it still parses.
    assert parse_wordle("finally!\nWordle 1,200 4/6\n🟩⬜⬜🟨⬜") == (1200, 4)


def test_expected_wordle_number():
    assert expected_puzzle_number(date(2021, 6, 19), date(2021, 6, 19), 0) == 0
    assert expected_puzzle_number(date(2021, 6, 20), date(2021, 6, 19), 0) == 1


def test_parse_connections_perfect():
    share = (
        "Connections\n"
        "Puzzle #1,248\n"
        "🟨🟨🟨🟨\n"
        "🟩🟩🟩🟩\n"
        "🟦🟦🟦🟦\n"
        "🟪🟪🟪🟪"
    )
    assert parse_connections(share) == (1248, 4)


def test_parse_connections_with_mistakes():
    share = (
        "Connections\n"
        "Puzzle #1248\n"
        "🟨🟨🟨🟨\n"
        "🟩🟪🟦🟨\n"
        "🟩🟩🟩🟩\n"
        "🟦🟦🟦🟦\n"
        "🟪🟪🟪🟪"
    )
    assert parse_connections(share) == (1248, 5)


def test_parse_connections_failed():
    # 4 mistakes plus the 4 groups the game reveals: 8 rows.
    share = (
        "Connections\n"
        "Puzzle #1248\n"
        "🟨🟨🟨🟨\n"
        "🟩🟪🟦🟨\n"
        "🟩🟩🟩🟩\n"
        "🟪🟦🟪🟦\n"
        "🟦🟩🟦🟨\n"
        "🟪🟨🟪🟩\n"
        "🟦🟦🟦🟦\n"
        "🟪🟪🟪🟪"
    )
    assert parse_connections(share) == (1248, 8)


def test_parse_connections_with_commentary():
    share = (
        "that purple group was evil\n"
        "Connections\n"
        "Puzzle #1248\n"
        "🟨🟨🟨🟨\n"
        "🟩🟩🟩🟩\n"
        "🟦🟦🟦🟦\n"
        "🟪🟪🟪🟪\n"
        "posting my wordle next"
    )
    assert parse_connections(share) == (1248, 4)


def test_parse_connections_rejects():
    # Sports Edition is a different game.
    assert parse_connections(
        "Connections: Sports Edition\nPuzzle #10\n"
        "🟨🟨🟨🟨\n🟩🟩🟩🟩\n🟦🟦🟦🟦\n🟪🟪🟪🟪"
    ) is None
    # Too few rows is not a finished share.
    assert parse_connections(
        "Connections\nPuzzle #1248\n🟨🟨🟨🟨\n🟩🟩🟩🟩\n🟦🟦🟦🟦"
    ) is None
    # A row that is not exactly 4 squares ends the block early.
    assert parse_connections(
        "Connections\nPuzzle #1248\n🟨🟨🟨\n🟩🟩🟩🟩\n🟦🟦🟦🟦\n🟪🟪🟪🟪"
    ) is None
    assert parse_connections("no puzzle here") is None
    assert parse_connections("") is None


def test_parse_krillion():
    share = "Krillion #139 🦐\n360\n\n🦑🐟🏮🐟🏮🫧🦑"
    assert parse_krillion(share) == (139, 360)
    assert parse_krillion("nice run!\nKrillion #1,039 🦐\n1,200\n\n🦑") == (
        1039,
        1200,
    )
    assert parse_krillion("Krillion #139\nnot a score\n\n🦑") is None
    assert parse_krillion("Krillion: #139 🦐\n360\n\n🦑") is None
    assert parse_krillion("") is None


def test_expected_puzzle_numbers():
    # Verified against dated answer guides: #367 was 12 June 2024,
    # #1245 was 7 Nov 2026, #1248 was 10 Nov 2026.
    connections_reference = (date(2023, 6, 12), 1)
    assert expected_puzzle_number(date(2023, 6, 12), *connections_reference) == 1
    assert expected_puzzle_number(date(2023, 6, 13), *connections_reference) == 2
    assert expected_puzzle_number(date(2024, 6, 12), *connections_reference) == 367
    assert expected_puzzle_number(date(2026, 11, 7), *connections_reference) == 1245
    assert expected_puzzle_number(date(2026, 11, 10), *connections_reference) == 1248

    krillion_reference = (date(2026, 12, 15), 153)
    assert expected_puzzle_number(date(2026, 12, 14), *krillion_reference) == 152
    assert expected_puzzle_number(date(2026, 12, 15), *krillion_reference) == 153
    assert expected_puzzle_number(date(2026, 12, 16), *krillion_reference) == 154


def test_choose_puzzle():
    assert choose_puzzle({1248, 1200}, 1248) == 1248
    assert choose_puzzle({1200}, 1248) is None
    assert choose_puzzle({139, 140}, None) == 140


def test_puzzle_matches_day():
    wordle, connections, krillion = GAMES
    day = date(2026, 11, 10)

    assert wordle.expected_number_for(day) == wordle.expected_number(day)
    assert puzzle_matches_day(wordle, wordle.expected_number_for(day), day)
    assert not puzzle_matches_day(
        wordle, wordle.expected_number_for(day + timedelta(days=1)), day
    )
    assert puzzle_matches_day(
        connections, connections.expected_number_for(day), day
    )
    assert not puzzle_matches_day(
        connections, connections.expected_number_for(day) + 1, day
    )
    assert puzzle_matches_day(krillion, krillion.expected_number_for(day), day)
    assert not puzzle_matches_day(
        krillion, krillion.expected_number_for(day) + 1, day
    )
    without_calendar = replace(wordle, expected_number=None)
    assert without_calendar.expected_number_for(day) is None
    assert puzzle_matches_day(without_calendar, 12345, day)


def test_pick_winners():
    best, winners = pick_winners({1: (3, "m1"), 2: (5, "m2")})
    assert best == 3
    assert winners == [(1, "m1")]
    # Ties share.
    best, winners = pick_winners({1: (4, "a"), 2: (4, "b"), 3: (6, "c")})
    assert best == 4
    assert sorted(user_id for user_id, _ in winners) == [1, 2]
    # A failed Connections solve (8 rows) loses to any finished solve.
    best, winners = pick_winners({1: (8, "a"), 2: (7, "b")})
    assert best == 7
    assert winners == [(2, "b")]
    best, winners = pick_winners(
        {1: (360, "a"), 2: (420, "b"), 3: (420, "c")},
        higher_is_better=True,
    )
    assert best == 420
    assert sorted(user_id for user_id, _ in winners) == [2, 3]
    assert is_better_score(420, 360, higher_is_better=True)
    assert not is_better_score(360, 420, higher_is_better=True)


def test_game_sections():
    wordle, connections, krillion = GAMES
    day = date(2026, 11, 10)
    alice = SimpleNamespace(author=SimpleNamespace(mention="<@1>"))
    bob = SimpleNamespace(author=SimpleNamespace(mention="<@2>"))

    wordle_info = {
        "winners": [(1, alice)],
        "best": 3,
        "data": {"winners": [{"user_id": 1, "display_name": "Alice"}]},
    }
    assert wordle.section(day, wordle_info) == (
        "🏆 **Wordle Winner, November 10, 2026**\n"
        "<@1> takes the crown with 3/6!\n\n"
        "**All-time standings**\n- Alice: 1 win"
    )

    connections_info = {
        "winners": [(1, alice)],
        "best": 8,
        "data": {"winners": [{"user_id": 1, "display_name": "Alice"}]},
    }
    assert connections.section(day, connections_info) == (
        "🧩 **Connections, November 10, 2026**\n"
        "<@1> takes the crown with 8 guesses! "
        "(Nobody solved it today.)\n\n"
        "**All-time standings**\n- Alice: 1 win"
    )

    krillion_info = {
        "winners": [(1, alice), (2, bob)],
        "best": 420,
        "data": {
            "winners": [
                {"user_id": 1, "display_name": "Alice"},
                {"user_id": 2, "display_name": "Bob"},
            ]
        },
    }
    assert krillion.section(day, krillion_info) == (
        "🦐 **Krillion, November 10, 2026**\n"
        "<@1>, <@2> share the crown with 420 points! "
        "(Tied scores share the role.)\n\n"
        "**All-time standings**\n- Alice: 1 win\n- Bob: 1 win"
    )


def test_record_result_logs_kept_and_ignored_shares():
    results = {}
    krillion = next(game for game in GAMES if game.key == "krillion")
    author = SimpleNamespace(id=42, display_name="Player")
    messages = [SimpleNamespace(author=author) for _ in range(3)]
    output = StringIO()

    with redirect_stdout(output):
        record_result(results, krillion, messages[0], 139, 360)
        record_result(results, krillion, messages[1], 139, 300)
        record_result(results, krillion, messages[2], 139, 420)

    assert results[(139, 42)] == (420, messages[2])
    assert output.getvalue().splitlines() == [
        "Found Krillion result: Player (ID 42), puzzle #139, score=360; "
        "kept as player's best; current best for puzzle #139 is 360 "
        "(leader(s): Player).",
        "Found Krillion result: Player (ID 42), puzzle #139, score=300; "
        "ignored; personal best remains score=360; not current best; "
        "current best for puzzle #139 is 360 (leader(s): Player).",
        "Found Krillion result: Player (ID 42), puzzle #139, score=420; "
        "replaced previous personal best score=360; current best for puzzle "
        "#139 is 420 (leader(s): Player).",
    ]


def test_record_result_logs_current_puzzle_best():
    results = {}
    wordle = next(game for game in GAMES if game.key == "wordle")
    messages = [
        SimpleNamespace(author=SimpleNamespace(id=1, display_name="lacasse")),
        SimpleNamespace(author=SimpleNamespace(id=2, display_name="brioche")),
    ]
    output = StringIO()

    with redirect_stdout(output):
        record_result(results, wordle, messages[0], 2001, 3)
        record_result(results, wordle, messages[1], 2001, 6)

    assert output.getvalue().splitlines() == [
        "Found Wordle result: lacasse (ID 1), puzzle #2001, score=3; "
        "kept as player's best; current best for puzzle #2001 is 3 "
        "(leader(s): lacasse).",
        "Found Wordle result: brioche (ID 2), puzzle #2001, score=6; "
        "kept as player's best; not current best; current best for puzzle "
        "#2001 is 3 (leader(s): lacasse).",
    ]


def test_games_to_run():
    assert games_to_run("wordle") == {"wordle"}
    assert games_to_run("connections") == {"connections"}
    assert games_to_run("krillion") == {"krillion"}
    assert games_to_run("all") == {"wordle", "connections", "krillion"}
    assert games_to_run("") == {"wordle", "connections", "krillion"}


def test_game_registry():
    keys = [game.key for game in GAMES]
    assert keys == ["wordle", "connections", "krillion"]
    assert games_to_run("all") == set(keys)
    wordle, connections, krillion = GAMES
    assert wordle.role_id_env == "WORDLE_ROLE_ID"
    assert wordle.role_name_env == "WORDLE_ROLE_NAME"
    assert connections.role_id_env == "CONNECTIONS_ROLE_ID"
    assert connections.role_name_env == "CONNECTIONS_ROLE_NAME"
    assert krillion.role_id_env == "KRILLION_ROLE_ID"
    assert krillion.role_name_env == "KRILLION_ROLE_NAME"
    assert krillion.high_score_wins is True
    for game in GAMES:
        assert callable(game.parse)
        assert game.expected_number is None or callable(game.expected_number)
        assert callable(game.section)
        assert game.default_role_name
        assert game.score_field
        assert game.wins_path.parent.name == "data"
        assert game.wins_path.name.endswith("wins.json")
        assert len(game.leaderboard_markers) == 2


def test_already_crowned():
    data = {"winners": [{"date": "2026-11-11", "user_id": 1}]}
    assert already_crowned(data, date(2026, 11, 11)) is True
    assert already_crowned(data, date(2026, 11, 12)) is False
    assert already_crowned({"winners": []}, date(2026, 11, 11)) is False


def test_day_bounds():
    start, end = day_bounds(date(2026, 11, 9))
    assert (end - start).days == 1
    assert start.tzinfo is not None
    assert start.hour == 0 and start.minute == 0

    eastern_start, eastern_end = day_bounds(date(2026, 11, 9), EASTERN)
    assert eastern_start.tzinfo is EASTERN
    assert eastern_start.hour == 0
    assert (
        eastern_start.astimezone(timezone.utc)
        - start.astimezone(timezone.utc)
    ) == timedelta(hours=-3)


def test_game_message_windows():
    wordle, connections, krillion = GAMES
    start, end = day_bounds(date(2026, 11, 9))
    previous_day_message = start - timedelta(hours=12)

    assert game_search_start(wordle, start) == start - timedelta(hours=24)
    assert game_search_start(connections, start) == start - timedelta(hours=24)
    assert game_search_start(krillion, start) == start - timedelta(hours=24)
    without_calendar = replace(wordle, expected_number=None)
    assert game_search_start(without_calendar, start) == start
    dst_start, _ = day_bounds(date(2026, 3, 9))
    assert (
        dst_start.astimezone(timezone.utc)
        - game_search_start(wordle, dst_start).astimezone(timezone.utc)
    ) == timedelta(hours=24)
    assert game_message_in_window(
        wordle, previous_day_message, start, end
    )
    assert game_message_in_window(
        connections, previous_day_message, start, end
    )
    assert game_message_in_window(
        krillion, previous_day_message, start, end
    )
    assert game_message_in_window(wordle, start, start, end)
    assert not game_message_in_window(wordle, end, start, end)
    assert not game_message_in_window(
        wordle, start - timedelta(hours=24, seconds=1), start, end
    )

    krillion_day = date(2026, 12, 15)
    krillion_start, krillion_end = day_bounds(krillion_day, krillion.timezone)
    late_pacific_result = datetime(
        2026, 12, 14, 21, 17, tzinfo=PACIFIC
    )
    assert krillion.timezone is EASTERN
    assert game_message_in_window(
        krillion, late_pacific_result, krillion_start, krillion_end
    )
    assert puzzle_matches_day(krillion, 153, krillion_day)
    assert not puzzle_matches_day(krillion, 154, krillion_day)


if __name__ == "__main__":
    tests = [
        test_parse_wordle,
        test_expected_wordle_number,
        test_parse_connections_perfect,
        test_parse_connections_with_mistakes,
        test_parse_connections_failed,
        test_parse_connections_with_commentary,
        test_parse_connections_rejects,
        test_parse_krillion,
        test_expected_puzzle_numbers,
        test_choose_puzzle,
        test_puzzle_matches_day,
        test_pick_winners,
        test_game_sections,
        test_record_result_logs_kept_and_ignored_shares,
        test_record_result_logs_current_puzzle_best,
        test_games_to_run,
        test_game_registry,
        test_already_crowned,
        test_day_bounds,
        test_game_message_windows,
    ]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"ALL {len(tests)} TESTS PASSED")
