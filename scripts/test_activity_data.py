"""Checks for financial-style code candles and safe, complete, incremental API collection."""

import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import activity_data as activity


NOW = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
CONFIG = {"github_username": "Haoming9527", "star_collaborator_repositories": [],
          "star_access_verified_at": "2026-10-30T12:00:00Z"}
PACKAGE = base64.b64encode(json.dumps({"dependencies": {"react": "19", "ai": "7"}}).encode()).decode()


def commit(sha="a" * 40, timestamp="2026-10-26T12:00:00Z", author="Haoming9527", parents=1):
    return {"sha": sha, "author": {"login": author} if author else None,
            "parents": [{}] * parents, "commit": {"committer": {"date": timestamp}}}


def owned(name, private=False, fork=False):
    return {"full_name": f"Haoming9527/{name}", "private": private, "fork": fork, "stargazers_count": 2}


class FakeClient(activity.GitHubClient):
    tree_sha = "b" * 40
    blob_sha = "c" * 40
    oversized_blob_sha = "0" * 40

    def __init__(self, summaries=None, stats=None, private=False, files=None, stars=2, repos=None, missing=()):
        super().__init__()
        self.summaries = summaries if summaries is not None else [commit()]
        self.stats = stats if stats is not None else {"additions": 20, "deletions": 7}
        self.private = private
        self.files = files or []
        self.stars = stars
        self.repos = repos if repos is not None else [owned("example")]
        self.paths = []
        self.missing = missing
        self.package = PACKAGE

    def get(self, path, accept=None):
        self.requests += 1
        self.paths.append(path)
        if path in self.missing:
            raise activity.NotFound(f"HTTP 404 for {path}")
        if path.startswith("/users/Haoming9527/repos?"):
            return [dict(repo, stargazers_count=self.stars) for repo in self.repos], {}
        if path.startswith("/search/issues?"):
            return {"total_count": 0, "incomplete_results": False, "items": []}, {}
        if "/commits?" in path:
            return self.summaries, {}
        if "/commits/" in path:
            return {"stats": self.stats, "files": self.files}, {}
        if path.endswith("/languages"):
            return {"TypeScript": 300, "CSS": 100}, {}
        if "/branches/" in path:
            return {"commit": {"sha": "d" * 40, "commit": {"tree": {"sha": self.tree_sha}}}}, {}
        if "/git/trees/" in path:
            return {"tree": [{"path": "package.json", "type": "blob", "sha": self.blob_sha},
                             {"path": "large/package.json", "type": "blob", "size": 1024 * 1024 + 1,
                              "sha": self.oversized_blob_sha},
                             {"path": "api/Dockerfile", "type": "blob"},
                             {"path": "node_modules/x/package.json", "type": "blob"}]}, {}
        if "/contents/" in path or path.endswith(f"/git/blobs/{self.blob_sha}"):
            return {"content": self.package}, {}
        if "/stargazers?" in path:
            self.star_accept = accept
            return [{"starred_at": f"2026-10-0{1 + i}T03:00:00Z"} for i in range(self.stars)], {}
        return {"private": self.private, "owner": {"login": "Haoming9527"}, "default_branch": "main",
                "size": 1, "pushed_at": "2026-10-29T00:00:00Z", "stargazers_count": self.stars}, {}


class CandleTests(unittest.TestCase):
    def test_positive_negative_and_empty_weeks(self):
        start = activity.parse_datetime("2026-10-05T00:00:00Z")
        end = activity.parse_datetime("2026-10-25T23:59:59Z")
        tape = [
            {"sha": "b", "timestamp": "2026-10-12T00:00:00Z", "additions": 3, "deletions": 20},
            {"sha": "a", "timestamp": "2026-10-05T00:00:00Z", "additions": 10, "deletions": 2},
        ]
        bars = activity.build_weeks(tape, start, end)
        self.assertEqual([(bar["open"], bar["high"], bar["low"], bar["close"]) for bar in bars],
                         [(0, 10, 0, 8), (8, 11, -9, -9), (-9, -9, -9, -9)])
        self.assertEqual([bar["commits"] for bar in bars], [1, 1, 0])

    def test_multiple_commits_capture_intraweek_excursions(self):
        tape = [
            {"sha": "a", "timestamp": "2026-10-26T00:00:00Z", "additions": 5, "deletions": 12},
            {"sha": "b", "timestamp": "2026-10-27T00:00:00Z", "additions": 20, "deletions": 1},
        ]
        bar = activity.build_weeks(tape, activity.parse_datetime("2026-10-26T00:00:00Z"), NOW)[0]
        self.assertEqual((bar["open"], bar["high"], bar["low"], bar["close"]), (0, 13, -7, 12))
        self.assertTrue(bar["partial"])

    def test_timezone_and_window_boundary(self):
        start = activity.parse_datetime("2026-10-26T00:00:00Z")
        tape = [
            {"sha": "a", "timestamp": "2026-10-26T07:59:59+08:00", "additions": 100, "deletions": 0},
            {"sha": "b", "timestamp": "2026-10-26T08:00:00+08:00", "additions": 9, "deletions": 1},
        ]
        bar = activity.build_weeks(tape, start, NOW)[0]
        self.assertEqual(bar["commits"], 1)
        self.assertEqual(bar["close"], 8)

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            activity.parse_datetime("2026-10-26T00:00:00")


class CollectionTests(unittest.TestCase):
    def test_deduplicates_filters_and_keeps_history_outside_the_window(self):
        client = FakeClient([
            commit(), commit(), commit("b" * 40, author="dependabot[bot]"),
            commit("c" * 40, parents=2), commit("d" * 40, timestamp="2025-10-26T12:00:00Z"),
            commit("e" * 40, author=None),
        ])
        snapshot = activity.collect(CONFIG, client, NOW)
        self.assertEqual(snapshot["totals"]["commits"], 1)
        self.assertEqual(snapshot["totals"]["net_lines"], 13)
        self.assertEqual([row["sha"][0] for row in snapshot["commits"]], ["d", "a"])
        self.assertEqual(snapshot["coverage"]["excluded"],
                         {"merge_commits": 1, "duplicate_commits": 1, "other_authors": 2})
        self.assertEqual(snapshot["window"]["start"], "2026-08-02T00:00:00Z")
        listing = next(path for path in client.paths if "/commits?" in path)
        self.assertNotIn("since=", listing)

    def test_deduplicates_same_sha_across_repositories(self):
        client = FakeClient(repos=[owned("example"), owned("other")])
        snapshot = activity.collect(CONFIG, client, NOW)
        self.assertEqual(len(snapshot["commits"]), 1)
        self.assertEqual(snapshot["coverage"]["excluded"]["duplicate_commits"], 1)
        self.assertEqual(sum("/commits/" in path for path in client.paths), 1)

    def test_shared_commit_uses_a_still_public_repository_when_the_first_disappears(self):
        first = activity.collect(CONFIG, FakeClient(repos=[owned("alpha"), owned("beta")]), NOW)
        client = FakeClient(repos=[owned("alpha", private=True), owned("beta")])
        refreshed = activity.collect(CONFIG, client, NOW, previous=first)
        self.assertNotIn("Haoming9527/alpha", json.dumps(refreshed))
        self.assertEqual(refreshed["commits"][0]["repository"], "Haoming9527/beta")
        self.assertIn("/beta/commit/", refreshed["commits"][0]["url"])
        self.assertFalse(any("/commits" in path for path in client.paths))
        self.assertEqual(first["commits"][0]["repository"], "Haoming9527/alpha")

    def test_missing_stats_or_private_repository_fails(self):
        for client in (FakeClient(stats={}), FakeClient(private=True)):
            with self.subTest(client=client), self.assertRaises(activity.CollectionError):
                activity.collect(CONFIG, client, NOW)

    def test_every_public_repository_counts_except_forks_profile_and_exclusions(self):
        repos = [owned("Zeta"), owned("alpha"), owned("forked", fork=True), owned("Haoming9527"),
                 owned("secret", private=True), owned("skip")]
        config = dict(CONFIG, activity_exclusions=["Haoming9527/skip"])
        snapshot = activity.collect(config, FakeClient(repos=repos), NOW)
        self.assertEqual([row["name"] for row in snapshot["repositories"]], ["Haoming9527/alpha", "Haoming9527/Zeta"])
        self.assertEqual(snapshot["coverage"]["repository_count"], 2)
        self.assertEqual(snapshot["coverage"]["excluded_repositories"], ["Haoming9527/skip"])

    def test_a_new_repository_is_counted_on_the_next_refresh(self):
        first = activity.collect(CONFIG, FakeClient(), NOW)
        second = activity.collect(CONFIG, FakeClient(repos=[owned("example"), owned("brand-new")]), NOW, previous=first)
        self.assertEqual([row["name"] for row in second["repositories"]], ["Haoming9527/brand-new", "Haoming9527/example"])
        self.assertEqual(second["coverage"]["reused_repositories"], 1)

    def test_foreign_or_invalid_names_are_rejected(self):
        for exclusions in (["someone/example"], ["not a repository"], "Haoming9527/example"):
            with self.subTest(exclusions=exclusions), self.assertRaises(activity.CollectionError):
                activity.validate_config(dict(CONFIG, activity_exclusions=exclusions))
        with self.assertRaises(activity.CollectionError):
            activity.collect(CONFIG, FakeClient(repos=[{"full_name": "someone/example", "private": False, "fork": False}]), NOW)
        with self.assertRaises(activity.CollectionError):
            activity.collect(CONFIG, FakeClient(repos=[owned("forked", fork=True)]), NOW)

    def test_language_lines_stack_stars_and_bytes(self):
        files = [{"filename": "src/app.tsx", "additions": 12, "deletions": 3},
                 {"filename": "styles/site.css", "additions": 4, "deletions": 4},
                 {"filename": "package-lock.json", "additions": 900, "deletions": 0},
                 {"filename": "node_modules/x/index.js", "additions": 50, "deletions": 0},
                 {"filename": "docker/Dockerfile", "additions": 2, "deletions": 0}]
        client = FakeClient(files=files)
        snapshot = activity.collect(CONFIG, client, NOW)
        self.assertEqual(snapshot["commits"][0]["languages"],
                         {"TypeScript": [12, 3], "CSS": [4, 4], "Dockerfile": [2, 0]})
        self.assertEqual(snapshot["languages"]["bytes"], {"TypeScript": 300, "CSS": 100})
        self.assertEqual(snapshot["stack"], {tool: ["Haoming9527/example"]
                                             for tool in ("AI SDK", "Docker", "Node.js", "React")})
        self.assertEqual(snapshot["stars"]["total"], 2)
        self.assertEqual(snapshot["stars"]["repositories"][0]["starred_on"], {"2026-10-01": 1, "2026-10-02": 1})
        self.assertEqual(client.star_accept, activity.STAR_ACCEPT)
        self.assertFalse(any("/branches/" in path for path in client.paths))
        self.assertFalse(any(path.endswith(client.oversized_blob_sha) for path in client.paths))

    def test_unchanged_repository_reuses_previous_snapshot(self):
        first = activity.collect(CONFIG, FakeClient(), NOW)
        client = FakeClient()
        second = activity.collect(CONFIG, client, NOW, previous=first)
        self.assertEqual(second["coverage"]["reused_repositories"], 1)
        self.assertEqual(second["commits"], first["commits"])
        self.assertFalse([path for path in client.paths
                          if any(part in path for part in ("/commits", "/languages", "/git/", "/branches/", "/stargazers"))])

    def test_new_stars_only_read_the_newest_page(self):
        first = activity.collect(CONFIG, FakeClient(stars=2), NOW)
        client = FakeClient(stars=3)
        second = activity.collect(CONFIG, client, NOW, previous=first)
        star_requests = [path for path in client.paths if "/stargazers?" in path]
        self.assertEqual(len(star_requests), 1)
        self.assertIn("page=1", star_requests[0])
        self.assertEqual(second["stars"]["repositories"][0]["starred_on"],
                         {"2026-10-01": 1, "2026-10-02": 1, "2026-10-03": 1})

    def test_stars_follow_verified_access_not_merged_prs_or_featured_projects(self):
        config = dict(CONFIG, star_collaborator_repositories=["team/no-pr", "TEAM/NO-PR", "Haoming9527/example"],
                      collaborations=[{"repository": "other/pr-only"}])
        external = {"repositories": [{"name": "other/pr-only", "merged_prs": 1}]}
        previous = {"schema_version": 3, "stars": {"repositories": [
            {"name": "other/pr-only", "stars": 10000, "starred_on": {"2026-01-01": 10000}}]}}
        client = FakeClient()
        with patch("collector.snapshot.collect_open_source", return_value=external):
            result = activity.collect(config, client, NOW, previous=previous)
        self.assertEqual([r["name"] for r in result["stars"]["repositories"]], ["Haoming9527/example", "team/no-pr"])
        self.assertEqual(result["stars"]["total"], 4)
        self.assertEqual(result["open_source"]["repositories"][0]["merged_prs"], 1)
        self.assertFalse(any("other/pr-only/stargazers" in path for path in client.paths))

    def test_star_ownership_is_independent_of_commit_exclusions_and_forks(self):
        client = FakeClient(repos=[owned("example"), owned("Haoming9527"), owned("forked", fork=True),
                                   owned("skip"), owned("secret", private=True)])
        result = activity.collect(dict(CONFIG, activity_exclusions=["Haoming9527/skip"]), client, NOW)
        self.assertEqual(sum(path.startswith("/users/Haoming9527/repos?") for path in client.paths), 1)
        self.assertEqual(len(result["repositories"]), 1)
        self.assertEqual({r["name"] for r in result["stars"]["repositories"]},
                         {"Haoming9527/example", "Haoming9527/Haoming9527", "Haoming9527/forked", "Haoming9527/skip"})

    def test_private_or_deleted_collaborator_projects_leave_no_cached_stars(self):
        class AccessClient(FakeClient):
            def get(self, path, accept=None):
                if path == "/repos/team/private":
                    return {"private": True, "stargazers_count": 50}, {}
                if path == "/repos/team/deleted":
                    raise activity.NotFound("HTTP 404")
                return super().get(path, accept)
        config = dict(CONFIG, star_collaborator_repositories=["team/private", "team/deleted"])
        stars = activity.collect(config, AccessClient(), NOW)["stars"]
        self.assertEqual([(r["name"], r["stars"]) for r in stars["repositories"]], [("Haoming9527/example", 2)])

    def test_stack_detection_reads_every_ecosystem(self):
        files = {
            "web/package.json": json.dumps({"dependencies": {"next": "16", "@ai-sdk/openai": "4"},
                                            "devDependencies": {"tailwindcss": "4"}}),
            "api/requirements.txt": "FastAPI==0.115\n# comment\ntorch>=2\n",
            "svc/pyproject.toml": '[project]\ndependencies = ["langchain>=0.3", "psycopg[binary]"]\n',
            "go/go.mod": "module x\nrequire github.com/gin-gonic/gin v1.10.0\n",
            "deploy/compose.yml": "services:\n  llm:\n    image: ollama/ollama\n",
        }
        client = activity.GitHubClient()
        def get(path, accept=None):
            if "/git/trees/" in path:
                return {"tree": [{"path": name, "type": "blob"} for name in [*files, "infra/main.tf", "node_modules/a/package.json"]]}, {}
            name = next(name for name in files if path.split("/contents/")[1].startswith(name.replace("/", "%2F"))
                        or path.split("/contents/")[1].startswith(name))
            return {"content": base64.b64encode(files[name].encode()).decode()}, {}
        client.get = get
        self.assertEqual(activity.detect_stack("Haoming9527/example", "main", client),
                         ["AI SDK", "Docker", "FastAPI", "Gin", "LangChain", "Next.js", "Node.js", "Ollama", "OpenAI",
                          "PostgreSQL", "PyTorch", "Tailwind CSS", "Terraform"])

    def test_logos_resolve_once_and_cache_misses_for_a_day(self):
        calls = []
        def fetch(url):
            calls.append(url)
            return '<svg viewBox="0 0 24 24"><script>x</script><path d="M0 0"/></svg>' if "python" in url else None
        logos = activity.resolve_logos(["Python", "JavaScript", "Mystery Lang"], {}, "2026-10-30", fetch)
        self.assertNotIn("JavaScript", logos)
        self.assertIn("<path", logos["Python"]["svg"])
        self.assertNotIn("script", logos["Python"]["svg"])
        self.assertEqual(logos["Mystery Lang"], {"missing": True, "checked": "2026-10-30"})
        calls.clear()
        again = activity.resolve_logos(["Python", "Mystery Lang"], logos, "2026-10-30", fetch)
        self.assertEqual((again, calls), (logos, []))

    def test_hidden_stargazer_list_keeps_the_count_without_dates(self):
        client = activity.GitHubClient()
        def get(path, accept=None):
            raise activity.NotFound("HTTP 404")
        client.get = get
        stars = activity.collect_stars([("other/project", 7)], client)
        self.assertEqual(stars["total"], 7)
        self.assertEqual(stars["repositories"][0], {"name": "other/project", "stars": 7, "starred_on": {}, "undated": 7})

    def test_refused_stargazer_list_dates_new_stars_when_first_seen(self):
        client = activity.GitHubClient()
        def get(path, accept=None):
            raise activity.Unavailable("HTTP 403")
        client.get = get
        previous = {"repositories": [{"name": "other/project", "stars": 5, "starred_on": {"2026-10-01": 5}}]}
        stars = activity.collect_stars([("other/project", 8)], client, previous, "2026-10-30")
        self.assertEqual(stars["repositories"][0],
                         {"name": "other/project", "stars": 8, "starred_on": {"2026-10-01": 5, "2026-10-30": 3}})
        self.assertEqual(stars["dated_on_observation"], ["other/project"])
        fewer = activity.collect_stars([("other/project", 4)], client, previous, "2026-10-30")
        self.assertEqual(fewer["repositories"][0]["undated"], -1)
        self.assertEqual(fewer["total"], 4)

    def test_pagination_follows_link_and_detects_loop(self):
        client = activity.ReplayClient({
            "/page1": {"body": [1], "headers": {"Link": '<https://api.github.com/page2>; rel="next"'}},
            "/page2": {"body": [2]},
        })
        self.assertEqual(list(client.pages("/page1")), [1, 2])
        client.responses["/page2"]["headers"] = {"Link": '<https://api.github.com/page2>; rel="next"'}
        with self.assertRaises(activity.CollectionError):
            list(client.pages("/page1"))

    def test_foreign_pagination_host_rejected_before_request(self):
        with self.assertRaises(activity.CollectionError):
            activity.GitHubClient("never-send-me").get("https://example.com/page2")

    def test_failed_refresh_preserves_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path, output_path = Path(directory) / "profile.json", Path(directory) / "activity.json"
            config_path.write_text(json.dumps(CONFIG), encoding="utf-8")
            output_path.write_text('{"schema_version": 3}', encoding="utf-8")
            with patch.object(activity.GitHubClient, "get", side_effect=activity.CollectionError("request failed")):
                result = activity.main(["--config", str(config_path), "--output", str(output_path)])
            self.assertEqual(result, 1)
            self.assertEqual(output_path.read_text(encoding="utf-8"), '{"schema_version": 3}')


class StackRefreshTests(unittest.TestCase):
    repository = "Haoming9527/LabAgent"
    root = f"/repos/{repository}"
    branch_tree = f"{root}/git/trees/main?recursive=1"
    pinned_tree = f"{root}/git/trees/{FakeClient.tree_sha}?recursive=1"
    manifest = f"{root}/git/blobs/{FakeClient.blob_sha}"

    def client(self, *missing, **kwargs):
        return FakeClient(repos=[owned("LabAgent")], missing=missing, **kwargs)

    def test_legacy_recordings_can_supply_contents_when_the_tree_has_blob_shas(self):
        client = activity.ReplayClient({
            self.branch_tree: {"body": {"tree": [{"path": "package.json", "type": "blob", "sha": FakeClient.blob_sha}]}},
            f"{self.root}/contents/package.json?ref=main": {"body": {"content": PACKAGE}},
        })
        self.assertIn("React", activity.detect_stack(self.repository, "main", client))

    def test_partial_tree_preserves_known_tools_and_retries_only_the_scan(self):
        previous = activity.collect(CONFIG, self.client(), NOW)
        previous["repositories"][0]["rules"] = "old"
        client = self.client()
        original = client.get

        def partial(path, accept=None):
            if path == self.branch_tree:
                return {"tree": [], "truncated": True}, {}
            return original(path, accept)

        client.get = partial
        pending = activity.collect(CONFIG, client, NOW, previous=previous)
        self.assertEqual(pending["stack"], previous["stack"])
        self.assertIn("truncated", pending["warnings"][0])
        retry = self.client()
        complete = activity.collect(CONFIG, retry, NOW, previous=pending)
        self.assertIn(self.branch_tree, retry.paths)
        self.assertFalse(any("/commits" in path for path in retry.paths))
        self.assertFalse(complete["warnings"])

    def test_branch_tree_404_recovers_using_the_default_branch_tree_sha(self):
        client = self.client(self.branch_tree)
        snapshot = activity.collect(CONFIG, client, NOW)
        self.assertIn(self.pinned_tree, client.paths)
        self.assertIn(self.manifest, client.paths)
        self.assertEqual(snapshot["stack"]["React"], [self.repository])
        self.assertFalse(snapshot["warnings"])

    def test_labagent_empty_head_clears_tools_but_keeps_history_and_deletions(self):
        # At the failed run, main pointed to a commit deleting the last files.
        # Both the branch and its empty Git tree returned 404 from the Trees endpoint.
        empty_tree = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        previous = activity.collect(CONFIG, self.client(), NOW)
        previous["repositories"][0]["pushed_at"] = "2026-10-28T00:00:00Z"
        pinned = f"{self.root}/git/trees/{empty_tree}?recursive=1"
        client = self.client(self.branch_tree, pinned, summaries=[commit(), commit("e" * 40)],
                             stats={"additions": 0, "deletions": 13})
        client.tree_sha = empty_tree
        cleared = activity.collect(CONFIG, client, NOW, previous=previous)
        self.assertEqual(cleared["totals"]["commits"], 2)
        self.assertEqual(cleared["totals"]["net_lines"], 0)
        self.assertFalse(cleared["stack"])
        self.assertFalse(cleared["warnings"])
        self.assertNotIn(pinned, client.paths)
        self.assertIn(f"{self.root}/branches/main", client.paths)
        # A verified empty tree is a completed scan, unlike an unknown 404.
        unchanged = self.client()
        cached = activity.collect(CONFIG, unchanged, NOW, previous=cleared)
        self.assertNotIn(self.branch_tree, unchanged.paths)
        self.assertFalse(cached["stack"])
        self.assertEqual(cached["commits"], cleared["commits"])

    def test_persistent_tree_404_omits_tools_without_a_matching_branch(self):
        previous = activity.collect(CONFIG, self.client(), NOW)
        previous["repositories"][0]["default_branch"] = "old"
        for cache in (None, previous):
            with self.subTest(has_cache=bool(cache)):
                client = self.client(self.branch_tree, self.pinned_tree)
                snapshot = activity.collect(CONFIG, client, NOW, previous=cache)
                self.assertEqual(client.paths.count(self.pinned_tree), 1)
                self.assertTrue(snapshot["coverage"]["complete"])
                self.assertEqual(snapshot["totals"]["net_lines"], 13)
                self.assertEqual(snapshot["stack"], {})
                self.assertIsNone(snapshot["repositories"][0]["rules"])
                self.assertIn(self.repository, " ".join(snapshot["warnings"]))

    def test_manifest_404_keeps_previous_tools_and_new_activity_then_retries_without_a_push(self):
        previous = activity.collect(CONFIG, self.client(), NOW)
        previous["repositories"][0]["pushed_at"] = "2026-10-28T00:00:00Z"
        client = self.client(self.manifest, summaries=[commit(), commit("e" * 40)])
        stale = activity.collect(CONFIG, client, NOW, previous=previous)
        self.assertEqual(stale["totals"]["commits"], 2)
        self.assertIn("React", stale["stack"])
        self.assertEqual(stale["stack"], previous["stack"])
        self.assertIsNone(stale["repositories"][0]["rules"])
        self.assertIn(self.repository, " ".join(stale["warnings"]))

        missing_head = self.client(self.branch_tree, f"{self.root}/branches/main")
        stale = activity.collect(CONFIG, missing_head, NOW, previous=stale)
        self.assertIn(self.branch_tree, missing_head.paths)
        self.assertEqual(stale["stack"], previous["stack"])
        self.assertIsNone(stale["repositories"][0]["rules"])

        retry = self.client()
        retry.blob_sha = "f" * 40
        retry.package = base64.b64encode(b"{}").decode()
        recovered = activity.collect(CONFIG, retry, NOW, previous=stale)
        self.assertIn(f"{self.root}/git/blobs/{retry.blob_sha}", retry.paths)
        self.assertFalse(any("/commits" in path or "/languages" in path for path in retry.paths))
        self.assertEqual(recovered["commits"], stale["commits"])
        self.assertNotIn("React", recovered["stack"])
        self.assertEqual(recovered["repositories"][0]["rules"], previous["repositories"][0]["rules"])
        self.assertFalse(recovered["warnings"])

    def test_core_404_still_fails_even_with_a_warm_cache(self):
        previous = activity.collect(CONFIG, self.client(), NOW)
        previous["repositories"][0]["pushed_at"] = "2026-10-28T00:00:00Z"
        sha = "e" * 40
        for missing in (self.root, f"{self.root}/commits/{sha}", f"{self.root}/languages"):
            with self.subTest(missing=missing), self.assertRaises(activity.NotFound):
                activity.collect(CONFIG, self.client(missing, summaries=[commit(sha)]), NOW, previous=previous)

    def test_malformed_manifest_response_is_not_treated_as_a_404(self):
        client = self.client()
        client.package = "!!!!"
        with self.assertRaises(activity.CollectionError):
            activity.collect(CONFIG, client, NOW)


class OpenSourceTests(unittest.TestCase):
    def setUp(self):
        self.sleep = self.enterContext(patch("collector.sources.time.sleep"))

    @staticmethod
    def item(number, repository="other/project"):
        return {"repository_url": f"https://api.github.com/repos/{repository}",
                "html_url": f"https://github.com/{repository}/pull/{number}",
                "title": f"Change {number}", "number": number, "updated_at": "2026-10-30T00:00:00Z",
                "pull_request": {"merged_at": f"2026-10-{1 + number % 28:02d}T00:00:00Z"}}

    def test_pr_search_pagination_and_repository_counts(self):
        client = activity.GitHubClient()
        def get(path):
            query = parse_qs(urlsplit(path).query)
            self.assertIn("is:public", query["q"][0].split())
            page = int(query["page"][0])
            items = [self.item(i) for i in (range(1, 101) if page == 1 else [101])]
            return {"total_count": 101, "incomplete_results": False, "items": items}, {}
        client.get = get
        result = activity.collect_open_source("Haoming9527", client)
        self.assertEqual(result["total_merged_prs"], 101)
        self.assertEqual(result["repository_count"], 1)
        self.assertEqual(result["repositories"][0]["merged_prs"], 101)
        self.assertEqual(len(result["recent"]), 5)

    def test_exclusions_join_query_and_merge_dates_are_kept(self):
        client = activity.GitHubClient()
        queries = []
        def get(path):
            queries.append(parse_qs(urlsplit(path).query)["q"][0].split())
            return {"total_count": 2, "incomplete_results": False, "items": [self.item(2), self.item(1)]}, {}
        client.get = get
        result = activity.collect_open_source("Haoming9527", client, ["gone/project"])
        self.assertIn("-repo:gone/project", queries[0])
        self.assertEqual(result["repositories"][0]["merged_at"], ["2026-10-02T00:00:00Z", "2026-10-03T00:00:00Z"])

    def test_own_repository_prs_count_in_the_total_but_not_as_collaborations(self):
        client = activity.GitHubClient()
        queries = []
        def get(path):
            queries.append(parse_qs(urlsplit(path).query)["q"][0].split())
            items = [self.item(1), self.item(2, "Haoming9527/app"), self.item(3, "haoming9527/tool")]
            return {"total_count": 3, "incomplete_results": False, "items": items}, {}
        client.get = get
        result = activity.collect_open_source("Haoming9527", client)
        self.assertNotIn("-user:Haoming9527", queries[0])
        self.assertEqual(result["total_merged_prs"], 3)
        self.assertEqual(result["external_merged_prs"], 1)
        self.assertEqual([row["name"] for row in result["repositories"]], ["other/project"])
        self.assertEqual([row["name"] for row in result["owned_repositories"]], ["Haoming9527/app", "haoming9527/tool"])
        self.assertIn("-user%3AHaoming9527", result["external_url"])

    def test_incomplete_truncated_or_undated_search_fails(self):
        missing = dict(self.item(1), pull_request={})
        for response in ({"incomplete_results": True},
                         {"incomplete_results": False, "total_count": 1001, "items": []},
                         {"incomplete_results": False, "total_count": 1, "items": []},
                         {"incomplete_results": False, "total_count": 1, "items": [missing]}):
            client = activity.GitHubClient()
            client.get = lambda path, response=response: (response, {})
            with self.subTest(response=response), self.assertRaises(activity.CollectionError):
                activity.collect_open_source("Haoming9527", client)

    @staticmethod
    def search_result(items, total=None, incomplete=False):
        return {"total_count": len(items) if total is None else total,
                "incomplete_results": incomplete, "items": items}

    def scripted_search(self, responses):
        client, calls = activity.GitHubClient(), []
        responses = iter(responses)
        def get(path):
            query = parse_qs(urlsplit(path).query)
            calls.append((int(query["page"][0]), int(query["per_page"][0])))
            response = next(responses)
            return response if isinstance(response, tuple) else (response, {})
        client.get = get
        return client, calls

    def test_unstable_search_restarts_with_fresh_accumulators(self):
        stale = [self.item(i, "stale/project") for i in range(1, 101)]
        cases = [self.search_result([], total=101), self.search_result([stale[0]], total=101),
                 self.search_result([self.item(101)], total=102),
                 self.search_result([self.item(101)], total=101, incomplete=True)]
        for bad_page in cases:
            with self.subTest(response=bad_page):
                fresh = [stale[0], self.item(2, "Haoming9527/app")]
                client, calls = self.scripted_search([
                    self.search_result(stale, total=101), bad_page, self.search_result(fresh)])
                result = activity.collect_open_source("Haoming9527", client)
                self.assertEqual(calls, [(1, 100), (2, 100), (1, 50)])
                self.assertEqual(result["total_merged_prs"], 2)
                self.assertEqual(result["external_merged_prs"], 1)
                self.assertEqual(result["repository_count"], 1)
                self.assertEqual(result["repositories"][0]["merged_prs"], 1)
                self.assertEqual(result["repositories"][0]["merged_at"], [fresh[0]["pull_request"]["merged_at"]])
                self.assertEqual([row["name"] for row in result["owned_repositories"]], ["Haoming9527/app"])
                self.assertEqual([row["url"] for row in result["recent"]], [item["html_url"] for item in fresh])

    def test_search_retry_budget_allows_recovery_but_rejects_persistent_shortfalls(self):
        bad = self.search_result([self.item(1)], total=2)
        good = self.search_result([self.item(2)])
        for recovery in (True, False):
            with self.subTest(recovery=recovery):
                self.sleep.reset_mock()
                client, calls = self.scripted_search([bad, bad, good if recovery else bad])
                if recovery:
                    result = activity.collect_open_source("Haoming9527", client)
                    self.assertEqual([row["number"] for row in result["recent"]], [2])
                else:
                    with self.assertRaises(activity.CollectionError):
                        activity.collect_open_source("Haoming9527", client)
                self.assertEqual(calls, [(1, 100), (1, 50), (1, 40)])
                self.assertEqual(self.sleep.call_count, 2)

    def test_short_intermediate_page_with_next_link_does_not_restart(self):
        client, calls = self.scripted_search([
            (self.search_result([self.item(1)], total=2),
             {"link": '<https://api.github.com/search/issues?page=2>; rel="next"'}),
            self.search_result([self.item(2)], total=2)])
        result = activity.collect_open_source("Haoming9527", client)
        self.assertEqual(calls, [(1, 100), (2, 100)])
        self.assertEqual(result["total_merged_prs"], 2)
        self.sleep.assert_not_called()

    def test_malformed_search_data_is_not_retried(self):
        responses = [self.search_result([dict(self.item(1), pull_request={})]),
                     self.search_result([dict(self.item(1), html_url="https://example.com/pull/1")]),
                     self.search_result([], total=1001), self.search_result([], total=True),
                     dict(self.search_result([]), items=None)]
        for response in responses:
            with self.subTest(response=response):
                self.sleep.reset_mock()
                client, calls = self.scripted_search([response])
                with self.assertRaises(activity.CollectionError):
                    activity.collect_open_source("Haoming9527", client)
                self.assertEqual(calls, [(1, 100)])
                self.sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
