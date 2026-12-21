"""Collect verified default-branch history and reuse it independently of stack scans."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any, Callable
from urllib.parse import urlencode

from .github import CollectionError, GitHubClient, iso, parse_datetime
from .sources import commit_detail
from .stack import resolve_stack


@dataclass
class History:
    repositories: list[dict[str, Any]] = field(default_factory=list)
    commits: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=lambda: dict.fromkeys(
        ("merge_commits", "duplicate_commits", "other_authors"), 0))
    reused: int = 0


def _read_branch(repository: str, default_branch: str, username: str, end: datetime,
                 client: GitHubClient, cached_commits: dict) -> dict:
    """Fetch authored non-merge commits and language sizes. A partial read fails the refresh."""
    shas = []
    excluded = dict.fromkeys(("merge_commits", "other_authors"), 0)
    query = urlencode({"sha": default_branch, "author": username, "until": iso(end), "per_page": 100})
    for summary in client.pages(f"/repos/{repository}/commits?{query}"):
        sha = summary.get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise CollectionError(f"Invalid commit SHA returned for {repository}")
        if (summary.get("author") or {}).get("login", "").lower() != username.lower():
            excluded["other_authors"] += 1
            continue
        if len(summary.get("parents", [])) > 1:
            excluded["merge_commits"] += 1
            continue
        try:
            committed_at = parse_datetime(summary.get("commit", {}).get("committer", {}).get("date"))
        except (TypeError, AttributeError, ValueError) as error:
            raise CollectionError(f"Missing commit timestamp for {repository}/{sha}") from error
        if sha not in cached_commits:
            cached_commits[sha] = commit_detail(repository, sha, committed_at, client)
        shas.append(sha)
    languages, _ = client.get(f"/repos/{repository}/languages")
    if not isinstance(languages, dict) or any(
            isinstance(size, bool) or not isinstance(size, int) or size < 0 for size in languages.values()):
        raise CollectionError(f"Invalid language breakdown for {repository}")
    return {"shas": shas, "excluded": excluded, "languages": languages, "empty": False}


def collect_history(username: str, repositories: list[str], client: GitHubClient, end: datetime,
                    previous: dict, progress: Callable[[str], None] | None = None) -> History:
    """Recheck visibility and ownership before reusing any previous repository data."""
    result = History()
    cached_repos = {row["name"].lower(): row for row in previous.get("repositories", [])}
    cached_commits = {row["sha"]: row for row in previous.get("commits", [])}
    seen_shas: set[str] = set()
    for repository in repositories:
        if progress:
            progress(f"Reading {repository}...")
        metadata, _ = client.get(f"/repos/{repository}")
        if metadata.get("private") is not False or metadata.get("visibility", "public") != "public":
            raise CollectionError(f"Refusing to publish activity from a nonpublic repository: {repository}")
        if metadata.get("owner", {}).get("login", "").lower() != username.lower():
            raise CollectionError(f"Repository ownership no longer matches {username}: {repository}")
        default_branch = metadata.get("default_branch")
        if not isinstance(default_branch, str) or not default_branch:
            raise CollectionError(f"No default branch found for {repository}")
        row = {"name": repository, "default_branch": default_branch, "pushed_at": metadata.get("pushed_at"),
               "stars": metadata.get("stargazers_count", 0), "language": metadata.get("language")}
        cached = cached_repos.get(repository.lower())
        unchanged = (cached is not None and cached.get("pushed_at") == row["pushed_at"]
                     and cached.get("default_branch") == default_branch
                     and all(sha in cached_commits for sha in cached["shas"]))
        if unchanged:
            row.update(shas=cached["shas"], languages=cached["languages"], excluded=cached["excluded"],
                       empty=cached.get("empty", False))
            result.reused += 1
        elif metadata.get("size") == 0 and not list(client.pages(f"/repos/{repository}/branches?per_page=100")):
            # GitHub answers 409 for commits in an empty repository.
            row.update(shas=[], languages={}, excluded={}, empty=True)
        else:
            row.update(_read_branch(repository, default_branch, username, end, client, cached_commits))

        stack, warning = resolve_stack(row, cached, client)
        row.update(stack)
        if warning:
            result.warnings.append(warning)
        for key, count in row["excluded"].items():
            result.excluded[key] += count
        for sha in row["shas"]:
            if sha in seen_shas:
                result.excluded["duplicate_commits"] += 1
                continue
            seen_shas.add(sha)
            # A shared SHA can outlive its original public repository. Only reuse its stats.
            result.commits.append({**cached_commits[sha], "repository": repository,
                                   "url": f"https://github.com/{repository}/commit/{sha}"})
        result.repositories.append(row)
        if progress:
            progress(f"  {len(row['shas'])} authored commits" + (" (unchanged)" if unchanged else ""))
    result.commits.sort(key=lambda commit: (commit["timestamp"], commit["sha"]))
    return result
