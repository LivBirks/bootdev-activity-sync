import datetime as dt
import json
import subprocess
from collections import Counter
from pathlib import Path

import pytest

from main import (
    HeatmapError,
    compute_todo,
    format_line,
    load_state,
    make_commit,
    parse_heatmap,
    run,
    save_state,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name):
    with open(FIXTURES / name) as json_data:
        return json.load(json_data)


# parse_heatmap with the sample fixture, checking the three days from Phase 0
def test_parse_heatmap_sample():
    result = parse_heatmap(load_fixture("heatmap_sample.json"))
    assert result[dt.date(2026, 8, 15)] == 24
    assert result[dt.date(2026, 8, 16)] == 82
    assert result[dt.date(2026, 8, 17)] == 17


# malformed fixture raises
def test_parse_heatmap_malformed_raises():
    with pytest.raises(HeatmapError, match="invalid data"):
        parse_heatmap(load_fixture("heatmap_sample_malformed.json"))


# empty fixture raises
def test_parse_heatmap_empty_raises():
    with pytest.raises(HeatmapError, match="No calendar data"):
        parse_heatmap(load_fixture("heatmap_sample_empty.json"))


# lessons and challenges are added together, github commits are not counted
def test_parse_heatmap_counts_lessons_and_challenges():
    raw = {
        "data": {
            "days": [
                {
                    "date": "2026-09-12",
                    "lessons": 18,
                    "challenges": 2,
                    "commitsByProvider": {"github": 4},
                }
            ]
        }
    }
    assert parse_heatmap(raw) == {dt.date(2026, 9, 12): 20}


# the old calendar shape from before the API changed raises
def test_parse_heatmap_old_shape_raises():
    raw = {"data": {"calendar": [{"date": "2026-08-15T00:00:00Z", "count": 24}]}}
    with pytest.raises(HeatmapError, match="data shape not valid"):
        parse_heatmap(raw)


# a missing state file means nothing synced yet
def test_load_state_missing_file(tmp_path):
    result = load_state(tmp_path / "missing.json")
    assert result == {}


# a valid state file loads with date keys
def test_load_state_sample():
    result = load_state(FIXTURES / "state_sample.json")
    assert result == {
        dt.date(2026, 8, 15): 24,
        dt.date(2026, 8, 16): 82,
        dt.date(2026, 8, 17): 17,
    }


# a corrupt state file raises
def test_load_state_corrupt_raises():
    with pytest.raises(json.decoder.JSONDecodeError):
        load_state(FIXTURES / "state_corrupt.json")


@pytest.fixture
def sample_state():
    return {
        dt.date(2026, 10, 31): 23,
        dt.date(2026, 8, 15): 24,
        dt.date(2026, 9, 1): 5,
    }


# round trip - save a dict with dt.date keys and load it back with load_state and assert its back to the same thing
def test_save_state_round_trip(tmp_path, sample_state):
    path = tmp_path / "state.json"
    save_state(sample_state, path)
    assert load_state(path) == sample_state


# the file on disk has string keys, read with plain json.load so load_state can't hide a mistake
def test_save_state_string_keys(tmp_path, sample_state):
    path = tmp_path / "state.json"
    save_state(sample_state, path)
    with open(path) as json_data:
        raw = json.load(json_data)
    assert raw == {
        "2026-08-15": 24,
        "2026-09-01": 5,
        "2026-10-31": 23,
    }


# keys are written in date order even when the input is not
def test_save_state_sorted_keys(tmp_path, sample_state):
    path = tmp_path / "state.json"
    save_state(sample_state, path)
    with open(path) as json_data:
        raw = json.load(json_data)
    assert list(raw) == sorted(raw)


# saving twice overwrites, it does not append
def test_save_state_overwrites(tmp_path, sample_state):
    path = tmp_path / "state.json"
    save_state(sample_state, path)
    new_state = {dt.date(2026, 11, 1): 3}
    save_state(new_state, path)
    assert load_state(path) == new_state


# empty state round trips
def test_save_state_empty(tmp_path):
    path = tmp_path / "state.json"
    save_state({}, path)
    assert load_state(path) == {}


# a bad key raises and leaves the existing file untouched
def test_save_state_bad_key_keeps_file(tmp_path, sample_state):
    path = tmp_path / "state.json"
    save_state(sample_state, path)
    with pytest.raises((TypeError, AttributeError)):
        save_state({"not a date": 1}, path)
    assert load_state(path) == sample_state


# the dict passed in is not changed
def test_save_state_input_unchanged(tmp_path, sample_state):
    path = tmp_path / "state.json"
    before = dict(sample_state)
    save_state(sample_state, path)
    assert sample_state == before


# a date not in state yet owes its full count
def test_compute_todo_new_date():
    activity = {dt.date(2026, 11, 1): 5}
    assert compute_todo(activity, {}) == {dt.date(2026, 11, 1): 5}


# a fully synced date is left out
def test_compute_todo_fully_synced():
    activity = {dt.date(2026, 11, 1): 5}
    state = {dt.date(2026, 11, 1): 5}
    assert compute_todo(activity, state) == {}


# a partly synced date owes the difference
def test_compute_todo_partly_synced():
    activity = {dt.date(2026, 11, 1): 5}
    state = {dt.date(2026, 11, 1): 2}
    assert compute_todo(activity, state) == {dt.date(2026, 11, 1): 3}


# boot.dev's count went down - never owe a negative, leave it out
def test_compute_todo_count_went_down():
    activity = {dt.date(2026, 11, 1): 3}
    state = {dt.date(2026, 11, 1): 5}
    assert compute_todo(activity, state) == {}


# a day with no activity owes nothing
def test_compute_todo_zero_activity():
    activity = {dt.date(2026, 11, 1): 0}
    assert compute_todo(activity, {}) == {}


# empty activity owes nothing
def test_compute_todo_empty_activity():
    state = {dt.date(2026, 11, 1): 5}
    assert compute_todo({}, state) == {}


# dates only in state are not in the result
def test_compute_todo_date_only_in_state():
    activity = {dt.date(2026, 11, 2): 1}
    state = {dt.date(2026, 11, 1): 5}
    assert compute_todo(activity, state) == {dt.date(2026, 11, 2): 1}


# a mix of all the cases at once
def test_compute_todo_mixed():
    activity = {
        dt.date(2026, 11, 1): 5,
        dt.date(2026, 11, 2): 5,
        dt.date(2026, 11, 3): 3,
        dt.date(2026, 11, 4): 4,
    }
    state = {
        dt.date(2026, 11, 1): 5,
        dt.date(2026, 11, 2): 2,
        dt.date(2026, 11, 3): 5,
    }
    assert compute_todo(activity, state) == {
        dt.date(2026, 11, 2): 3,
        dt.date(2026, 11, 4): 4,
    }


# neither input is changed
def test_compute_todo_inputs_unchanged():
    activity = {dt.date(2026, 11, 1): 5, dt.date(2026, 11, 2): 1}
    state = {dt.date(2026, 11, 1): 2}
    activity_before = dict(activity)
    state_before = dict(state)
    compute_todo(activity, state)
    assert activity == activity_before
    assert state == state_before


# dates before start_date are skipped, start_date itself is included
def test_compute_todo_start_date():
    activity = {
        dt.date(2026, 10, 31): 2,
        dt.date(2026, 11, 1): 3,
        dt.date(2026, 11, 2): 4,
    }
    result = compute_todo(activity, {}, start_date=dt.date(2026, 11, 1))
    assert result == {
        dt.date(2026, 11, 1): 3,
        dt.date(2026, 11, 2): 4,
    }


# start_date of None means no limit
def test_compute_todo_no_start_date():
    activity = {dt.date(2020, 1, 1): 2, dt.date(2026, 11, 1): 3}
    assert compute_todo(activity, {}, start_date=None) == activity


# the log line shows the date and which activity of the day it is
def test_format_line():
    assert format_line(dt.date(2026, 10, 20), 2, 3) == "2026-10-20 · activity 2 of 3"


# single digit months and days are zero padded
def test_format_line_zero_padded():
    assert format_line(dt.date(2026, 1, 5), 1, 1) == "2026-01-05 · activity 1 of 1"


@pytest.fixture
def scratch_repo(tmp_path):
    # a throwaway repo with a fake identity, so nothing can reach a real graph
    for command in (
        ["git", "init", "--quiet"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Test"],
        ["git", "config", "commit.gpgsign", "false"],
    ):
        subprocess.run(command, cwd=tmp_path, check=True)
    return tmp_path


def git(repo, *args):
    result = subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


# one commit is dated midday on the given day, for both author and committer
def test_make_commit_dates(scratch_repo):
    save_state({dt.date(2026, 10, 20): 1}, scratch_repo / "synced.json")
    make_commit(scratch_repo, dt.date(2026, 10, 20), 1, 3)
    midday = dt.datetime(2026, 10, 20, 12, tzinfo=dt.UTC)
    # git prints UTC as Z, so compare datetimes rather than strings
    for field in ("%aI", "%cI"):
        stamp = git(scratch_repo, "log", "-1", f"--format={field}")
        assert dt.datetime.fromisoformat(stamp) == midday


# the commit message is the log line
def test_make_commit_message(scratch_repo):
    save_state({dt.date(2026, 10, 20): 1}, scratch_repo / "synced.json")
    make_commit(scratch_repo, dt.date(2026, 10, 20), 1, 3)
    assert (
        git(scratch_repo, "log", "-1", "--format=%s") == "2026-10-20 · activity 1 of 3"
    )


# LOG.md and synced.json both go into the same commit
def test_make_commit_includes_state(scratch_repo):
    save_state({dt.date(2026, 10, 20): 1}, scratch_repo / "synced.json")
    make_commit(scratch_repo, dt.date(2026, 10, 20), 1, 3)
    files = git(scratch_repo, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(files) == ["LOG.md", "synced.json"]
    assert git(scratch_repo, "status", "--porcelain") == ""


# each commit appends a line to LOG.md rather than replacing it
def test_make_commit_appends(scratch_repo):
    date = dt.date(2026, 10, 20)
    for n in (1, 2):
        save_state({date: n}, scratch_repo / "synced.json")
        make_commit(scratch_repo, date, n, 2)
    assert (scratch_repo / "LOG.md").read_text() == (
        "2026-10-20 · activity 1 of 2\n2026-10-20 · activity 2 of 2\n"
    )
    assert git(scratch_repo, "rev-list", "--count", "HEAD") == "2"


# a failed git command raises instead of carrying on quietly
def test_make_commit_without_state_raises(scratch_repo):
    with pytest.raises(subprocess.CalledProcessError):
        make_commit(scratch_repo, dt.date(2026, 10, 20), 1, 1)


@pytest.fixture
def small_heatmap():
    return {
        dt.date(2026, 10, 20): 2,
        dt.date(2026, 10, 18): 3,
        dt.date(2026, 10, 19): 0,
        dt.date(2026, 10, 21): 1,
    }


def commits_per_day(repo):
    dates = git(repo, "log", "--format=%ad", "--date=short").splitlines()
    return Counter(dt.date.fromisoformat(date) for date in dates)


# each day gets as many commits as boot.dev says, and no commits on empty days
def test_run_commits_per_day(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo)
    expected = {date: count for date, count in small_heatmap.items() if count}
    assert commits_per_day(scratch_repo) == expected


# commits are made oldest first
def test_run_oldest_first(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo)
    dates = git(scratch_repo, "log", "--reverse", "--format=%ad", "--date=short")
    assert dates.splitlines() == sorted(dates.splitlines())


# the state file ends up matching boot.dev and is committed, not left dirty
def test_run_saves_state(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo)
    expected = {date: count for date, count in small_heatmap.items() if count}
    assert load_state(scratch_repo / "synced.json") == expected
    assert git(scratch_repo, "status", "--porcelain") == ""


# running again makes no new commits
def test_run_twice_makes_nothing_new(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo)
    before = git(scratch_repo, "rev-list", "--count", "HEAD")
    run(small_heatmap, scratch_repo)
    assert git(scratch_repo, "rev-list", "--count", "HEAD") == before


# a partly synced day continues its numbering and only makes the missing commits
def test_run_continues_partly_synced(scratch_repo):
    date = dt.date(2026, 10, 20)
    run({date: 2}, scratch_repo)
    run({date: 4}, scratch_repo)
    assert commits_per_day(scratch_repo) == {date: 4}
    assert (scratch_repo / "LOG.md").read_text().splitlines() == [
        "2026-10-20 · activity 1 of 2",
        "2026-10-20 · activity 2 of 2",
        "2026-10-20 · activity 3 of 4",
        "2026-10-20 · activity 4 of 4",
    ]


# days before start_date are not committed
def test_run_start_date(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo, start_date=dt.date(2026, 10, 20))
    assert commits_per_day(scratch_repo) == {
        dt.date(2026, 10, 20): 2,
        dt.date(2026, 10, 21): 1,
    }


# the full sample fixture matches day for day
@pytest.mark.slow
def test_run_sample_fixture(scratch_repo):
    heatmap = parse_heatmap(load_fixture("heatmap_sample.json"))
    run(heatmap, scratch_repo)
    expected = {date: count for date, count in heatmap.items() if count}
    assert commits_per_day(scratch_repo) == expected


# a dry run makes no commits and writes no files
def test_run_dry_run_changes_nothing(scratch_repo, small_heatmap):
    run(small_heatmap, scratch_repo, dry_run=True)
    assert git(scratch_repo, "rev-list", "--all", "--count") == "0"
    assert sorted(path.name for path in scratch_repo.iterdir()) == [".git"]


# a dry run on a partly synced repo leaves its state and history alone
def test_run_dry_run_keeps_existing_state(scratch_repo):
    date = dt.date(2026, 10, 20)
    run({date: 2}, scratch_repo)
    state_before = (scratch_repo / "synced.json").read_text()
    log_before = (scratch_repo / "LOG.md").read_text()
    run({date: 4}, scratch_repo, dry_run=True)
    assert git(scratch_repo, "rev-list", "--count", "HEAD") == "2"
    assert (scratch_repo / "synced.json").read_text() == state_before
    assert (scratch_repo / "LOG.md").read_text() == log_before


# a dry run prints the same lines a real run would write to LOG.md
def test_run_dry_run_prints_lines(scratch_repo, capsys):
    date = dt.date(2026, 10, 20)
    run({date: 2}, scratch_repo, dry_run=True)
    output = capsys.readouterr().out
    assert "would commit: 2026-10-20 · activity 1 of 2" in output
    assert "would commit: 2026-10-20 · activity 2 of 2" in output
    assert "Total: 2 commits would be made across 1 days" in output
