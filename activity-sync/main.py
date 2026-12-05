import argparse
import datetime as dt
import json
import os
import subprocess
from pathlib import Path

import requests

STATE_FILE = "synced.json"
LOG_FILE = "LOG.md"


class HeatmapError(Exception):
    pass


def fetch_heatmap(username: str, timezone: str) -> dict:
    response = requests.get(
        f"https://api.boot.dev/v1/users/public/{username}/activity_heatmap?timezone={timezone}",
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def parse_heatmap(raw: dict):
    # a day's activity is lessons + challenges; commitsByProvider is left out,
    # otherwise the commits this script makes would be counted back in
    if "data" not in raw or "days" not in raw["data"]:
        raise HeatmapError("data shape not valid")
    if not raw["data"]["days"]:
        raise HeatmapError("No calendar data")
    if not all(
        type(day.get("date")) is str
        and type(day.get("lessons")) is int
        and type(day.get("challenges")) is int
        for day in raw["data"]["days"]
    ):
        raise HeatmapError("invalid data")
    new_dict = {
        dt.date.fromisoformat(day["date"]): day["lessons"] + day["challenges"]
        for day in raw["data"]["days"]
    }
    return new_dict


def load_state(path):
    try:
        with open(path) as json_data:
            raw = json.load(json_data)
            return {dt.date.fromisoformat(date): count for date, count in raw.items()}
    except FileNotFoundError:
        return {}


def save_state(state, path):
    formatted = {dt.date.isoformat(date): count for date, count in state.items()}
    with open(path, mode="w") as json_data:
        json.dump(formatted, json_data, sort_keys=True, indent=4)


def compute_todo(activity, state, start_date=None):
    result = {}
    for date, count in activity.items():
        if start_date is not None and date < start_date:
            continue
        owed = count - state.get(date, 0)
        if owed > 0:
            result[date] = owed
    return result


def format_line(date, n, total):
    return f"{date} · activity {n} of {total}"


def make_commit(repo, date, n, total):
    # state must already be saved: synced.json goes in this commit so
    # recording progress never needs an extra commit dated today
    line = format_line(date, n, total)
    with open(repo / LOG_FILE, mode="a") as log:
        log.write(line + "\n")
    # midday UTC stays on the same date in every timezone GitHub might show
    timestamp = f"{date}T12:00:00+00:00"
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": timestamp,
        "GIT_COMMITTER_DATE": timestamp,
    }
    subprocess.run(["git", "add", LOG_FILE, STATE_FILE], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "--quiet", "-m", line], cwd=repo, env=env, check=True
    )


def run(heatmap, repo, start_date=None, dry_run=False):
    state_path = repo / STATE_FILE
    state = load_state(state_path)
    todo = compute_todo(heatmap, state, start_date)
    if not todo:
        print("Nothing to sync")
        return
    for date, owed in sorted(todo.items()):
        total = heatmap[date]
        # continue numbering from what's already synced, e.g. 3, 4, 5 of 5
        for n in range(state.get(date, 0) + 1, total + 1):
            if dry_run:
                # nothing is written: no LOG.md, no synced.json, no git
                print(f"would commit: {format_line(date, n, total)}")
                continue
            state[date] = n
            save_state(state, state_path)
            make_commit(repo, date, n, total)
        if not dry_run:
            print(f"{date}: {owed}")
    verb = "would be made" if dry_run else "made"
    print(f"Total: {sum(todo.values())} commits {verb} across {len(todo)} days")


def main():
    parser = argparse.ArgumentParser(
        prog="BootdevActivitySync",
        description="Syncs activity from Boot.dev to GitHub",
        epilog="See README.md for more info.",
    )
    parser.add_argument("username")
    parser.add_argument(
        "-t",
        "--timezone",
        default="Europe/London",
        help="timezone Boot.dev groups days by (default: %(default)s)",
    )
    parser.add_argument(
        "-s",
        "--start-date",
        type=dt.date.fromisoformat,
        help="only sync from this date, YYYY-MM-DD (default: all history)",
    )
    parser.add_argument(
        "-r",
        "--repo",
        type=Path,
        required=True,
        help="path to the git repo the activity commits go into",
    )
    parser.add_argument(
        "-n",
        "--dry-run",
        action="store_true",
        help="print what would be committed and change nothing",
    )
    args = parser.parse_args()
    if not (args.repo / ".git").exists():
        parser.error(f"{args.repo} is not a git repo")
    raw_json = fetch_heatmap(args.username, args.timezone)
    heatmap = parse_heatmap(raw_json)
    run(heatmap, args.repo, args.start_date, args.dry_run)


if __name__ == "__main__":
    main()
