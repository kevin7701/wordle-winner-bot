"""Discord client and command-line entry point for the daily winner bot.

The game parsers, rules, and registry live in game_logic.py. Wins-log and
leaderboard persistence live in storage.py.
"""

import argparse
import asyncio
import os
import sys
import traceback
from datetime import date, datetime, timedelta

import discord
from dotenv import load_dotenv

from game_logic import (
    GAMES,
    PACIFIC,
    choose_puzzle,
    day_bounds,
    game_message_in_window,
    game_search_start,
    games_to_run,
    pick_winners,
    puzzle_matches_day,
    record_result,
)
from storage import (
    already_crowned,
    load_wins,
    previous_holder_ids,
    save_wins,
    update_readme,
)

load_dotenv()

# A normal run takes seconds. Fail loudly instead of hanging forever, so a
# stuck scheduled run shows up as failed instead of burning Actions minutes.
RUN_TIMEOUT_SECONDS = 300


def resolve_role(guild, role_id, role_name):
    if role_id:
        return guild.get_role(int(role_id))
    return discord.utils.get(guild.roles, name=role_name)


async def apply_roles(guild, role, holder_ids, winner_ids):
    """Remove the role from its current holders, add it to the winners.

    Returns True on success, False on a 403 (with the cause printed).
    """
    try:
        for user_id in holder_ids:
            member = guild.get_member(user_id)
            if member is None:
                member = await guild.fetch_member(user_id)
            await member.remove_roles(role, reason=f"{role.name}: new day")
        for user_id in winner_ids:
            member = guild.get_member(user_id)
            if member is None:
                member = await guild.fetch_member(user_id)
            await member.add_roles(role, reason=role.name)
    except discord.Forbidden:
        print(
            "ERROR: Discord refused the role change (403). Check that the bot "
            'has the "Manage Roles" permission and that its own role sits '
            f'ABOVE "{role.name}" in Server Settings > Roles.'
        )
        return False
    return True


class WordleBot(discord.Client):
    def __init__(self, *, target_day, dry_run, games="all", force=False):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(intents=intents)
        self.target_day = target_day
        self.dry_run = dry_run
        self.games = games_to_run(games)
        self.force = force
        self.exit_code = 0

    async def on_ready(self):
        try:
            self.exit_code = await asyncio.wait_for(
                self.crown(), timeout=RUN_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            print(
                f"ERROR: timed out after {RUN_TIMEOUT_SECONDS // 60} minutes. "
                "The run was stuck; see the last printed step above."
            )
            self.exit_code = 1
        except Exception:
            traceback.print_exc()
            self.exit_code = 1
        finally:
            await self.close()

    async def crown_game(self, guild, game, results):
        """Crown one game. Returns (info dict or None, had_error bool).

        info has winners [(user_id, message)], best score, and the updated
        wins data, for the announcement. A game with no scores, or in dry
        run mode, returns (None, False) after printing what happened.
        """
        role = resolve_role(
            guild,
            os.environ.get(game.role_id_env) or "",
            os.environ.get(game.role_name_env) or game.default_role_name,
        )
        if role is None:
            print(
                f'ERROR: could not find role "{game.default_role_name}". '
                "Create it first."
            )
            return None, True
        if not results:
            print(
                f"No {game.name} scores found for {self.target_day}. "
                "Nothing to crown."
            )
            return None, False

        expected = game.expected_number_for(self.target_day)
        puzzles = {puzzle for puzzle, _ in results}
        puzzle = choose_puzzle(puzzles, expected)
        day_results = {
            user_id: (score, message)
            for (result_puzzle, user_id), (score, message) in results.items()
            if result_puzzle == puzzle
        }
        best, winners = pick_winners(
            day_results, higher_is_better=game.high_score_wins
        )
        winner_names = ", ".join(
            message.author.display_name for _, message in winners
        )
        print(
            f"{game.name} {self.target_day} (#{puzzle}): best score {best}, "
            f"winner(s): {winner_names}"
        )

        # The wins file is the record of crowned days, and it is only
        # written after the role changes succeed, so "recorded" means
        # "crowned". Skip a day already there instead of announcing twice.
        # --force overrides this for a deliberate re-crown.
        data = load_wins(game.wins_path)
        if not self.force and already_crowned(data, self.target_day):
            print(
                f"{game.name} {self.target_day} was already crowned. "
                "Skipping (use --force to re-crown)."
            )
            return None, False

        if self.dry_run:
            return None, False

        # Role holders come from the wins log plus the currently cached holders.
        holder_ids = previous_holder_ids(data)
        holder_ids.update(member.id for member in role.members)
        ok = await apply_roles(
            guild, role, holder_ids, [user_id for user_id, _ in winners]
        )
        if not ok:
            return None, True

        for user_id, message in winners:
            data["winners"].append(
                {
                    "date": self.target_day.isoformat(),
                    "puzzle": puzzle,
                    "user_id": user_id,
                    "display_name": message.author.display_name,
                    game.score_field: best,
                    "message_id": message.id,
                }
            )
        save_wins(data, game.wins_path)
        update_readme(data, self.target_day, *game.leaderboard_markers)
        return {"winners": winners, "best": best, "data": data}, False

    async def crown(self):
        """Do the day's crowning for the selected games. Returns an exit code."""
        guild_id = int(os.environ["GUILD_ID"])
        channel_id = int(os.environ["CHANNEL_ID"])

        guild = self.get_guild(guild_id)
        if guild is None:
            print(f"ERROR: could not find server {guild_id}. Is the bot in it?")
            return 1

        channel = guild.get_channel(channel_id)
        if channel is None:
            channel = await self.fetch_channel(channel_id)

        selected = [game for game in GAMES if game.key in self.games]
        game_windows = {
            game.key: day_bounds(self.target_day, game.timezone)
            for game in selected
        }
        history_start = min(
            game_search_start(game, game_windows[game.key][0])
            for game in selected
        )
        history_end = max(
            game_windows[game.key][1]
            for game in selected
        )
        expected_descriptions = []
        for game in selected:
            expected = game.expected_number_for(self.target_day)
            if expected is None:
                expected_descriptions.append(f"{game.name} latest puzzle")
            else:
                expected_descriptions.append(f"{game.name} #{expected}")
        expected_bits = ", ".join(expected_descriptions)
        print(
            f"Scanning #{channel.name} for {self.target_day} ({expected_bits})..."
        )

        # One history pass serves every game; users' repeated shares keep their
        # best score for each puzzle.
        results = {game.key: {} for game in selected}
        async for message in channel.history(
            after=history_start, before=history_end, oldest_first=True
        ):
            if message.author.bot:
                continue
            for game in selected:
                start, end = game_windows[game.key]
                if not game_message_in_window(
                    game, message.created_at, start, end
                ):
                    continue
                parsed = game.parse(message.content)
                if parsed is not None:
                    puzzle, score = parsed
                    if not puzzle_matches_day(game, puzzle, self.target_day):
                        expected = game.expected_number_for(self.target_day)
                        print(
                            f"Ignored {game.name} result from "
                            f"{message.author.display_name}: puzzle #{puzzle}; "
                            f"expected #{expected} for {self.target_day}."
                        )
                        continue
                    record_result(results[game.key], game, message, puzzle, score)

        errors = False
        sections = []
        for game in selected:
            info, error = await self.crown_game(guild, game, results[game.key])
            errors = errors or error
            if info is not None:
                sections.append(game.section(self.target_day, info))

        if self.dry_run:
            print("Dry run: no roles changed, no files written, no announcement sent.")
            return 1 if errors else 0

        if not sections:
            print("No scores found today. Nothing to announce.")
            return 1 if errors else 0

        announcement = "\n\n".join(sections)
        # Silent mentions do not send push or desktop notifications.
        await channel.send(announcement, silent=True)
        print("Crowned and announced (silent, no ping).")
        return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description="Crown daily game winners.")
    parser.add_argument(
        "--date",
        help="Target day as YYYY-MM-DD (default: yesterday, Pacific time)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would happen without changing roles, files, or messages",
    )
    parser.add_argument(
        "--games",
        choices=[game.key for game in GAMES] + ["all"],
        default="all",
        help="Which games to crown (default: all)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-crown even if the day is already recorded in the wins log",
    )
    args = parser.parse_args()

    if args.date:
        target_day = date.fromisoformat(args.date)
    else:
        target_day = datetime.now(PACIFIC).date() - timedelta(days=1)

    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        print("DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in,")
        print("or set the DISCORD_TOKEN, GUILD_ID, and CHANNEL_ID secrets in GitHub.")
        return 2
    for variable in ("GUILD_ID", "CHANNEL_ID"):
        if not os.environ.get(variable):
            print(f"{variable} is not set. See .env.example.")
            return 2

    bot = WordleBot(
        target_day=target_day,
        dry_run=args.dry_run,
        games=args.games,
        force=args.force,
    )
    bot.run(token)
    return bot.exit_code


if __name__ == "__main__":
    sys.exit(main())
