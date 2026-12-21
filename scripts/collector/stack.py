"""Read a repository's technology stack and reuse successful scans between refreshes."""
from __future__ import annotations

import base64
import json
import re
import tomllib
from typing import Any
from urllib.parse import quote, urlencode

import catalog

from .github import CollectionError, GitHubClient, NotFound


# Keep the old Contents endpoint's inline size limit when fetching blobs.
MAX_MANIFEST_BYTES = 1024 * 1024

# Git's empty tree, as reported by `git hash-object -t tree --stdin` with zero bytes.
# GitHub can return 404 for this object even when the branch and its history exist.
EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class _TruncatedTree(CollectionError):
    """A partial Git tree cannot establish which tools are absent."""


def resolve_stack(row: dict[str, Any], cached: dict[str, Any] | None, client: GitHubClient) -> tuple[dict, str | None]:
    """Return the stack cache fields and an optional warning. Only a completed scan is reusable."""
    if row["empty"]:
        return {"stack": [], "rules": catalog.RULES_VERSION}, None

    repository, branch = row["name"], row["default_branch"]
    if cached and cached.get("default_branch") != branch:
        cached = None
    if (cached and cached.get("pushed_at") == row["pushed_at"]
            and cached.get("rules") == catalog.RULES_VERSION):
        return {"stack": cached["stack"], "rules": catalog.RULES_VERSION}, None

    try:
        tools = detect_stack(repository, branch, client)
    except (NotFound, _TruncatedTree) as error:
        reason = "HTTP 404" if isinstance(error, NotFound) else "truncated Git tree"
        tools = cached["stack"] if cached else []
        fallback = "using cached tools" if tools else "omitting tools"
        # Invalidate only the stack scan, even if pushed_at stays unchanged.
        warning = f"Stack unavailable for {repository} on {branch} ({reason}), {fallback} until the next refresh."
        return {"stack": tools, "rules": None}, warning
    return {"stack": tools, "rules": catalog.RULES_VERSION}, None


def detect_stack(repository: str, branch: str, client: GitHubClient) -> list[str]:
    """Scan manifests and layout, retrying a missing tree or manifest once by tree SHA."""
    try:
        return _scan_tree(repository, branch, client)
    except NotFound:
        # A branch can move during a scan. Start over from the current head's tree.
        head, _ = client.get(f"/repos/{repository}/branches/{quote(branch, safe='')}")
        try:
            tree_sha = head["commit"]["commit"]["tree"]["sha"]
        except (KeyError, TypeError) as error:
            raise CollectionError(f"Missing head tree SHA for {repository}/{branch}") from error
        if tree_sha == EMPTY_TREE_SHA:
            return []
        return _scan_tree(repository, branch, client, tree_sha=_checked_sha(tree_sha, repository))


def _checked_sha(value: Any, repository: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", value):
        raise CollectionError(f"Invalid Git object SHA for {repository}")
    return value


def _manifest(repository: str, branch: str, item: dict[str, Any], client: GitHubClient) -> str:
    path = item["path"]
    contents = f"/repos/{repository}/contents/{quote(path)}?{urlencode({'ref': branch})}"
    blob = f"/repos/{repository}/git/blobs/{_checked_sha(item['sha'], repository)}" if "sha" in item else None
    body = client.file_at(contents, blob)
    if (not isinstance(body, dict) or not isinstance(body.get("content"), str)
            or body.get("encoding", "base64") != "base64"):
        raise CollectionError(f"Missing base64 manifest {repository}/{path}")
    try:
        return base64.b64decode("".join(body["content"].split()), validate=True).decode("utf-8", "replace")
    except ValueError as error:
        raise CollectionError(f"Unreadable manifest {repository}/{path}") from error


def package_names(base: str, text: str) -> tuple[str, set[str]]:
    """Dependency names declared by one manifest, keyed by ecosystem."""
    def python_name(spec: str) -> str:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", spec)
        return match.group(1).lower().replace("_", "-") if match else ""
    try:
        if base == "package.json":
            manifest = json.loads(text)
            return "npm", {name for field in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
                           for name in (manifest.get(field) or {})}
        if base.startswith("requirements"):
            return "python", {python_name(line) for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "-"))}
        if base in ("pyproject.toml", "Pipfile", "Cargo.toml"):
            data = tomllib.loads(text)
            if base == "Cargo.toml":
                return "cargo", set(data.get("dependencies", {})) | set(data.get("dev-dependencies", {}))
            project = data.get("project", {})
            specs = list(project.get("dependencies", [])) + [spec for group in project.get("optional-dependencies", {}).values() for spec in group]
            names = {python_name(spec) for spec in specs} | set(data.get("packages", {})) | set(data.get("dev-packages", {}))
            names |= set(data.get("tool", {}).get("poetry", {}).get("dependencies", {}))
            return "python", {name.lower().replace("_", "-") for name in names}
    except (ValueError, TypeError, AttributeError, tomllib.TOMLDecodeError):
        pass
    return "", set()


def _scan_tree(repository: str, branch: str, client: GitHubClient, *, tree_sha: str | None = None) -> list[str]:
    ref = tree_sha or branch
    tree, _ = client.get(f"/repos/{repository}/git/trees/{quote(ref, safe='')}?recursive=1")
    if not isinstance(tree, dict) or not isinstance(tree.get("tree"), list):
        raise CollectionError(f"Missing Git tree for {repository}/{ref}")
    if tree.get("truncated"):
        raise _TruncatedTree(f"Truncated Git tree for {repository}/{ref}")
    paths, manifests = [], []
    for item in tree["tree"]:
        if (not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"]
                or item.get("type") not in ("blob", "tree", "commit")):
            raise CollectionError(f"Invalid Git tree entry for {repository}/{ref}")
        path = item["path"]
        if item["type"] != "blob" or not catalog.IGNORED_DIRECTORIES.isdisjoint(path.split("/")):
            continue
        paths.append(path)
        if path.rsplit("/", 1)[-1] in catalog.MANIFESTS:
            manifests.append(item)
    facts: dict[str, Any] = {"npm": set(), "python": set(), "cargo": set(), "go": "", "maven": "", "text": "",
                             "files": {path.rsplit("/", 1)[-1] for path in paths}, "paths": paths}
    for item in manifests[:24]:
        size = item.get("size", 0)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise CollectionError(f"Invalid manifest size for {repository}/{item['path']}")
        if size > MAX_MANIFEST_BYTES:
            continue
        text = _manifest(repository, branch, item, client)
        base = item["path"].rsplit("/", 1)[-1]
        ecosystem, names = package_names(base, text)
        if ecosystem:
            facts[ecosystem] |= names
        elif base == "go.mod":
            facts["go"] += text
        elif base in ("pom.xml", "build.gradle", "build.gradle.kts"):
            facts["maven"] += text
        elif base not in ("package.json", "pyproject.toml", "Pipfile", "Cargo.toml") and not base.startswith("requirements"):
            facts["text"] += text.lower() + "\n"
    return sorted(name for name, rules in catalog.TOOLS.items() if catalog.tool_matches(rules, facts))
