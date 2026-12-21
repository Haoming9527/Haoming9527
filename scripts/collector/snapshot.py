"""Builds the snapshot: configuration checks, cached all-time commits and the weekly candles."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable

from candles import build_candle

from .github import CollectionError, GitHubClient, NotFound, UTC, iso, parse_datetime
from .history import collect_history
from .sources import collect_open_source, collect_stars, resolve_logos


METHODOLOGY = (
    "Candles cover UTC days, Monday-start weeks, months, quarters or years. The "
    "index starts at zero before the first collected commit. Commits are ordered by Git "
    "committer timestamp, then SHA. For each commit, additions raise the index "
    "before deletions lower it. Open is the previous close; high and low capture "
    "those constructed excursions; close is cumulative additions minus deletions. "
    "The additions-first convention is a visualization rule, not a measured "
    "within-commit timeline. Only commits authored by the configured GitHub user "
    "and reachable from the default branches of their public, non-fork repositories are counted. "
    "Merge commits are excluded to avoid recounting merged changes. Identical "
    "SHAs across repositories are counted once. Binary-file changes may have zero "
    "line statistics. Line volume is activity, not productivity or financial value."
)


REPOSITORY_NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")


def validate_config(config: dict[str, Any]) -> tuple[str, list[str], int]:
    """Returns the username, the repositories to leave out of the charts, and the window in days."""
    username = config.get("github_username", "")
    exclusions = config.get("activity_exclusions", [])
    days = config.get("activity_days", 90)
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", username):
        raise CollectionError("profile.json needs a valid github_username")
    if not isinstance(exclusions, list):
        raise CollectionError("activity_exclusions must be a list of owner/repository names")
    if isinstance(days, bool) or not isinstance(days, int) or not 7 <= days <= 366:
        raise CollectionError("activity_days must be an integer between 7 and 366")
    for repository in exclusions:
        if not isinstance(repository, str) or not REPOSITORY_NAME.fullmatch(repository):
            raise CollectionError(f"Invalid activity exclusion: {repository!r}")
        if repository.split("/")[0].lower() != username.lower():
            raise CollectionError(f"Activity exclusion is not owned by {username}: {repository}")
    return username, exclusions, days


def public_repositories(username: str, client: GitHubClient) -> list[dict]:
    """One validated owner listing supplies both the activity and star indexes."""
    owned = []
    for repo in client.pages(f"/users/{username}/repos?type=owner&per_page=100"):
        name = repo.get("full_name", "")
        if not isinstance(name, str) or not REPOSITORY_NAME.fullmatch(name) or name.split("/")[0].lower() != username.lower():
            raise CollectionError(f"Unexpected repository in the owner listing: {name!r}")
        if repo.get("private") is False and repo.get("visibility", "public") == "public":
            owned.append(repo)
    return owned


def activity_repositories(username: str, owned: list[dict], exclusions: list[str]) -> list[str]:
    """Exclude forks, automated profile commits and the admin's activity exclusions."""
    skip = {name.lower() for name in exclusions} | {f"{username}/{username}".lower()}
    names = [repo["full_name"] for repo in owned if not repo.get("fork") and repo["full_name"].lower() not in skip]
    if not names:
        raise CollectionError(f"No public repositories to count for {username}")
    return sorted(names, key=str.lower)


def contribution_exclusions(config: dict[str, Any]) -> list[str]:
    exclusions = config.get("contribution_exclusions", [])
    if not isinstance(exclusions, list) or not all(
            isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", name) for name in exclusions):
        raise CollectionError("contribution_exclusions must be a list of owner/repository names")
    return exclusions


def star_repositories(config: dict[str, Any], client: GitHubClient, owned: list[dict]) -> list[tuple[str, int]]:
    """Owned public repositories plus the user's verified write-access projects.

    Actions' repository token cannot inspect the user's permissions elsewhere.
    sync_star_access.py refreshes the external list with the user's own token;
    this collector refreshes public star counts without publishing private names.
    Star coverage is independent of commit exclusions and featured collaborations.
    """
    access = config.get("star_collaborator_repositories")
    if not isinstance(access, list) or not all(
            isinstance(name, str) and REPOSITORY_NAME.fullmatch(name) for name in access):
        raise CollectionError("Run scripts/sync_star_access.py to verify collaborator access for the stars index")
    try:
        parse_datetime(config.get("star_access_verified_at"))
    except (TypeError, AttributeError, ValueError) as error:
        raise CollectionError("The stars index needs a dated collaborator-access verification") from error
    targets = {repo["full_name"].lower(): (repo["full_name"], repo.get("stargazers_count", 0)) for repo in owned}
    for name in access:
        if name.lower() in targets:
            continue
        try:
            repo, _ = client.get(f"/repos/{name}")
        except NotFound:
            continue
        if repo.get("private") is not False or repo.get("visibility", "public") != "public":
            continue
        targets[name.lower()] = (name, repo.get("stargazers_count", 0))
    if any(isinstance(count, bool) or not isinstance(count, int) or count < 0 for _, count in targets.values()):
        raise CollectionError("Invalid repository star count")
    return sorted(targets.values(), key=lambda target: target[0].lower())


def build_weeks(commits: list[dict[str, Any]], start: datetime, end: datetime) -> list[dict[str, Any]]:
    monday = start.date() - timedelta(days=start.weekday())
    grouped: dict[date, list[dict[str, Any]]] = {}
    while monday <= end.date():
        grouped[monday] = []
        monday += timedelta(days=7)
    for commit in sorted(commits, key=lambda row: (parse_datetime(row["timestamp"]), row["sha"])):
        timestamp = parse_datetime(commit["timestamp"])
        if start <= timestamp <= end:
            grouped[timestamp.date() - timedelta(days=timestamp.weekday())].append(commit)
    weeks = []
    index = 0
    for monday, rows in grouped.items():
        sunday = monday + timedelta(days=6)
        candle = build_candle(index, rows)
        weeks.append({"start": monday.isoformat(), "end": sunday.isoformat(),
                      "partial": monday < start.date() or sunday >= end.date(), **candle})
        index = candle["close"]
    return weeks


def collect(config: dict[str, Any], client: GitHubClient, now: datetime,
            progress: Callable[[str], None] | None = None, previous: dict[str, Any] | None = None,
            fetch: Callable[[str], str | None] | None = None) -> dict[str, Any]:
    username, activity_exclusions, days = validate_config(config)
    exclusion_names = contribution_exclusions(config)
    owned = public_repositories(username, client)
    repositories = activity_repositories(username, owned, activity_exclusions)
    previous = previous if (previous or {}).get("schema_version") == 3 else {}
    end = now.astimezone(UTC).replace(microsecond=0)
    start = datetime.combine(end.date() - timedelta(days=days - 1), time.min, UTC)
    history = collect_history(username, repositories, client, end, previous, progress)
    rows, commits = history.repositories, history.commits
    window = [commit for commit in commits if start <= parse_datetime(commit["timestamp"]) <= end]
    weeks = build_weeks(window, start, end)
    additions = sum(commit["additions"] for commit in window)
    deletions = sum(commit["deletions"] for commit in window)
    if progress:
        progress("Reading public merged pull requests and stargazers...")
    open_source = collect_open_source(username, client, exclusion_names)
    for external in open_source["repositories"]:
        metadata, _ = client.get(f"/repos/{external['name']}")
        external["stars"] = metadata.get("stargazers_count", 0)
        external["language"] = metadata.get("language")
    stars = collect_stars(star_repositories(config, client, owned), client, previous.get("stars"), end.date().isoformat())
    stars["access_verified_at"] = config["star_access_verified_at"]
    language_bytes: dict[str, int] = {}
    stack: dict[str, list[str]] = {}
    for row in rows:
        for language, size in row["languages"].items():
            language_bytes[language] = language_bytes.get(language, 0) + size
        for tool in row["stack"]:
            stack.setdefault(tool, []).append(row["name"])
    logos = resolve_logos(list(language_bytes) + list(stack), previous.get("logos", {}), end.date().isoformat(), fetch)
    return {
        "schema_version": 3,
        "github_username": username,
        "generated_at": iso(end),
        "window": {"start": iso(start), "end": iso(end), "days": days, "timezone": "UTC"},
        "totals": {"additions": additions, "deletions": deletions, "commits": len(window),
                   "net_lines": additions - deletions, "active_weeks": sum(week["commits"] > 0 for week in weeks)},
        "weeks": weeks,
        "repositories": rows,
        "coverage": {"scope": "Every public, non-fork repository the user owns except the profile repository and "
                              "activity_exclusions; default branches; authored non-merge commits; all time",
                     "complete": True, "repository_count": len(repositories), "reused_repositories": history.reused,
                     "excluded_repositories": activity_exclusions,
                     "api_requests": client.requests, "excluded": history.excluded,
                     "commits_with_truncated_file_lists": sum(commit.get("files_truncated", False) for commit in commits)},
        "warnings": history.warnings,
        "methodology": METHODOLOGY,
        "commits": commits,
        "open_source": open_source,
        "languages": {"bytes": dict(sorted(language_bytes.items(), key=lambda pair: (-pair[1], pair[0]))),
                      "scope": "GitHub Linguist bytes in the counted public repositories' default branches"},
        "stack": dict(sorted(stack.items())),
        "logos": logos,
        "stars": stars,
    }


def write_snapshot(path: Path, snapshot: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent,
                                         prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(snapshot, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def load_previous(path: Path) -> dict[str, Any] | None:
    """The last snapshot seeds the cache; an unreadable one just means a full refresh."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
