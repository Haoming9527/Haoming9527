"""Checks for the market-board renderer: every page is complete, and the chart maths is right."""

import base64
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import render_profile as render
from board import pages, svg


NOW = "2026-10-30T04:00:00Z"   # 12:00 on 30 Oct in Singapore, the configured timezone
CONFIG = {
    "github_username": "Haoming9527", "display_name": "Economist", "role": "R&D AI Engineer",
    "portfolio": "https://example.com/", "utc_offset_hours": 8,
    "projects": [{"repository": "Haoming9527/app", "name": "App", "ticker": "APP", "logo": "fixture.png"}],
    "collaborations": [{"repository": "other/project", "name": "Project", "logo": "fixture.png"}],
    "achievements": [{"rank": "Winner", "event": "Event", "tag": "App", "logo": "fixture.png", "url": "https://example.com/"}],
}


def commit(day: str, additions: int, deletions: int, sha: str, repository: str = "Haoming9527/app") -> dict:
    return {"sha": sha * 40, "repository": repository, "timestamp": f"{day}T02:00:00Z", "additions": additions,
            "deletions": deletions, "languages": {"TypeScript": [additions, deletions]}, "url": "https://example.com/"}


def snapshot(commits: list[dict]) -> dict:
    return {
        "schema_version": 3, "github_username": "Haoming9527", "generated_at": NOW,
        "window": {"start": "2026-08-01T00:00:00Z", "end": NOW, "days": 90, "timezone": "UTC"},
        "coverage": {"complete": True}, "commits": commits, "logos": {},
        "open_source": {"url": "https://github.com/search?q=x", "repositories": [
            {"name": "other/project", "merged_prs": 2, "url": "https://github.com/other/project", "language": "TypeScript",
             "stars": 9, "merged_at": ["2026-09-01T00:00:00Z", "2026-10-29T00:00:00Z"]}]},
        "languages": {"bytes": {"TypeScript": 300, "CSS": 100}},
        "stack": {"React": ["Haoming9527/app"]},
        "stars": {"total": 9, "repositories": [{"name": "other/project", "stars": 9, "starred_on": {"2026-10-01": 9}}]},
    }


HISTORY = [commit("2026-10-20", 100, 10, "a"), commit("2026-10-25", 50, 80, "b"), commit("2026-10-29", 20, 5, "c")]


class AssetFixtureTests(unittest.TestCase):
    """Dashboard users can delete unused assets; unit tests own their image files."""

    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.logos = Path(directory) / "logos"
        self.logos.mkdir()
        # Valid, distinct one-pixel PNGs keep theme-selection assertions meaningful.
        light = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")
        dark = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC")
        for name, data in (("fixture.png", light), ("wordmark-light.png", light), ("wordmark-dark.png", dark)):
            (self.logos / name).write_bytes(data)
        for name in ("typescript.svg", "css.svg", "react.svg"):
            (self.logos / name).write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M0 0h24v24H0z"/></svg>',
                encoding="utf-8")
        self.enterContext(patch.object(svg, "LOGOS", self.logos))
        self.enterContext(patch.object(pages, "LOGOS", self.logos))


class DashboardEditTests(AssetFixtureTests):
    def render_config(self, config):
        render.check_config(config)
        return render.build(snapshot(HISTORY), config, "BASE/")

    def test_replacing_logos_then_deleting_the_old_file_renders_all_sections(self):
        png = (self.logos / "wordmark-dark.png").read_bytes()
        # A valid one-pixel JPEG, independent of installed imaging libraries.
        jpeg = base64.b64decode(
            "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/"
            "2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAABAAEDASIAAhEBAxEB/"
            "8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2Jyggk"
            "KFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
            "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEE"
            "BSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOU"
            "lZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD9U6KKKAP/2Q==")
        vector = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="M1 2h13v17H1z"/></svg>'
        (self.logos / "replacement.PNG").write_bytes(png)
        (self.logos / "replacement.jpg").write_bytes(jpeg)
        (self.logos / "replacement.SVG").write_text(vector, encoding="utf-8")
        (self.logos / "fixture.png").unlink()
        replacements = {
            "replacement.PNG": "data:image/png;base64," + base64.b64encode(png).decode(),
            "replacement.jpg": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
            "replacement.SVG": 'd="M1 2h13v17H1z"',
        }
        for filename, expected in replacements.items():
            config = json.loads(json.dumps(CONFIG))
            for section in ("projects", "collaborations", "achievements"):
                config[section][0]["logo"] = filename
            files, _, _, _ = self.render_config(config)
            for name, content in files.items():
                if re.match(r"(?:[dwmqy]-(?:project|collab)-0|record-0)-", name):
                    with self.subTest(file=filename, widget=name):
                        self.assertIn(expected, content)

    def test_switching_to_wordmarks_then_back_to_a_logo_renders_both_themes(self):
        config = json.loads(json.dumps(CONFIG))
        for section in ("projects", "collaborations"):
            entry = config[section][0]
            del entry["logo"]
            entry["wordmark"] = {"light": "wordmark-light.png", "dark": "wordmark-dark.png"}
        files, _, _, _ = self.render_config(config)
        for code in render.VIEWS:
            for kind in ("project", "collab"):
                for theme in ("light", "dark"):
                    expected = base64.b64encode((self.logos / f"wordmark-{theme}.png").read_bytes()).decode()
                    other = "dark" if theme == "light" else "light"
                    unwanted = base64.b64encode((self.logos / f"wordmark-{other}.png").read_bytes()).decode()
                    for suffix in ("", "-m"):
                        widget = files[f"{code.lower()}-{kind}-0-{theme}{suffix}.svg"]
                        self.assertIn(expected, widget)
                        self.assertNotIn(unwanted, widget)
        for section in ("projects", "collaborations"):
            config[section][0].pop("wordmark")
            config[section][0]["logo"] = "fixture.png"
        (self.logos / "wordmark-light.png").unlink()
        (self.logos / "wordmark-dark.png").unlink()
        self.render_config(config)

    def test_svg_wordmarks_use_the_correct_image_mime_type(self):
        config = json.loads(json.dumps(CONFIG))
        vector = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 20"><path d="M1 2h70v12H1z"/></svg>'
        (self.logos / "wordmark.SVG").write_text(vector, encoding="utf-8")
        for section in ("projects", "collaborations"):
            config[section][0].pop("logo")
            config[section][0]["wordmark"] = {"light": "wordmark.SVG", "dark": "wordmark.SVG"}
        files, _, _, _ = self.render_config(config)
        expected = "data:image/svg+xml;base64," + base64.b64encode(vector.encode()).decode()
        for name, content in files.items():
            if re.match(r"[dwmqy]-(?:project|collab)-0-", name):
                with self.subTest(widget=name):
                    self.assertIn(expected, content)

    def test_removing_entries_and_their_unused_logo_leaves_empty_sections_valid(self):
        config = json.loads(json.dumps(CONFIG))
        for section in ("projects", "collaborations", "achievements"):
            config[section] = []
        (self.logos / "fixture.png").unlink()
        files, readme, range_pages, _ = self.render_config(config)
        self.assertFalse(any(re.match(r"(?:[dwmqy]-(?:project|collab)-\d|record-\d)", name) for name in files))
        self.assertIn("w-lh-title", readme)
        self.assertEqual(set(range_pages), {"D", "M", "Q", "Y"})

    def test_legacy_banner_settings_are_ignored_when_editing_labels(self):
        config = json.loads(json.dumps(CONFIG))
        config["banner"] = {"file": "new-banner.PNG", "alt": 'New skyline & "night"'}
        config["projects"][0]["name"] = 'Research & "Tools"'
        files, readme, range_pages, _ = self.render_config(config)
        for page in (readme, *range_pages.values()):
            self.assertNotIn("new-banner.PNG", page)
            self.assertNotIn("New skyline", page)
        self.assertIn('Research &amp; &quot;Tools&quot;', files["w-project-0-light.svg"])


class PageTests(AssetFixtureTests):
    def test_stars_hover_describes_access_and_not_merged_pull_requests(self):
        _, readme, pages, _ = render.build(snapshot(HISTORY), CONFIG, "BASE/")
        for page in [readme, *pages.values()]:
            self.assertIn('title="My repos and projects with collaborator access"', page)
            self.assertNotIn("Stars on my repositories plus the projects that merged my pull requests", page)

    def test_every_page_only_references_generated_widgets(self):
        files, readme, pages, missing = render.build(snapshot(HISTORY), CONFIG, "BASE/")
        self.assertEqual(sorted(pages), ["D", "M", "Q", "Y"])
        self.assertEqual(missing, [])
        for page in [readme, *pages.values()]:
            names = set(re.findall(r"BASE/assets/gen/([a-z0-9-]+)-light\.svg", page))
            self.assertTrue(names)
            for name in names:
                for variant in ("light", "dark", "light-m", "dark-m"):
                    self.assertIn(f"{name}-{variant}.svg", files)
        self.assertIn("tab-w-on", readme)
        self.assertIn("w-range", readme)

    def test_each_header_part_has_its_own_hover(self):
        files, readme, pages, _ = render.build(snapshot(HISTORY), CONFIG, "BASE/")
        for name, hover in (("w-lh-open", "Open: the index 7 days ago."), ("w-lh-vol", "Vol: commits in the last 7 days."),
                            ("w-lh-c", "C: the index now"), ("w-lh-ma5", "MA5: average close of the last 5 weeks")):
            with self.subTest(part=name):
                self.assertRegex(readme, re.escape(f"BASE/assets/gen/{name}-light.svg") + r'"[^>]*title="' + re.escape(hover))
                self.assertIn(f"{name}-dark-m.svg", files)
        self.assertNotIn("lh-ma5", pages["Y"])   # too few yearly candles for an average

    def test_switching_the_banner_only_changes_the_first_image_in_every_view(self):
        prefix = "https://raw.githubusercontent.com/Haoming9527/Haoming9527/main/assets/banners/"
        nyse = "New York Stock Exchange on Broad Street"
        nasdaq = "Nasdaq MarketSite in Times Square"
        boards = {}
        for settings, filename, alt in (
            ({}, "nyse-detail.svg", nyse),
            ({"profile_banner": "nasdaq"}, "nasdaq.svg", nasdaq),
            ({"profile_banner_style": "original"}, "nyse-banner.png", nyse),
            ({"profile_banner": "nyse", "profile_banner_style": "mono"}, "nyse-mono.svg", nyse),
            ({"profile_banner": "nasdaq", "profile_banner_style": "mono"}, "nasdaq-mono.svg", nasdaq),
            ({"profile_banner": "nyse", "profile_banner_style": "pixel"}, "nyse-detail.svg", nyse),
            ({"profile_banner": "nasdaq", "profile_banner_style": "pixel"}, "nasdaq.svg", nasdaq),
            ({"profile_banner": "nyse", "profile_banner_style": "original"}, "nyse-banner.png", nyse),
            ({"profile_banner": "nasdaq", "profile_banner_style": "original"}, "nasdaq-original.jpg", nasdaq),
        ):
            config = {**CONFIG, **settings}
            render.check_config(config)
            files, readme, views, _ = render.build(snapshot(HISTORY), config, "BASE/")
            self.assertFalse(any(name.endswith(("-nyse.svg", "-nasdaq.svg")) for name in files))
            for code, page in {"W": readme, **views}.items():
                with self.subTest(settings=settings, view=code):
                    top, _, board = page.partition("</p>")
                    self.assertEqual(top.count("<img "), 1)
                    self.assertIn(f'<img src="{prefix}{filename}"', top)
                    self.assertIn('width="100%"', top)
                    self.assertIn(f'alt="{alt}"', top)
                    self.assertNotRegex(top, r'height=|<(?:a|source|pre|details)\b')
                    self.assertIn('alt="Live tape"', board)
                    self.assertIn('alt="Lines index"', board)
                    self.assertEqual(board, boards.setdefault(code, board))

    def test_banner_assets_include_an_original_and_two_self_contained_vectors(self):
        folder = render.ROOT / "assets/banners"
        for exchange, (_, images) in pages.BANNERS.items():
            with self.subTest(exchange=exchange, style="original"):
                original = folder / images["original"]
                signature = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff"}[original.suffix]
                with original.open("rb") as image:
                    self.assertEqual(image.read(len(signature)), signature)
            for style in ("mono", "pixel"):
                with self.subTest(exchange=exchange, style=style):
                    root = ElementTree.parse(folder / images[style]).getroot()
                    self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")
                    width, height = int(root.attrib["width"]), int(root.attrib["height"])
                    self.assertEqual(root.attrib["viewBox"], f"0 0 {width} {height}")
                    self.assertEqual(width, 3 * height)
                    self.assertIsNotNone(root.find(".//{*}path"))
                    self.assertIsNone(root.find(".//*[@id='lines-index']"))
                    for tag in ("image", "script", "foreignObject", "text"):
                        self.assertIsNone(root.find(f".//{{*}}{tag}"))
                    colors = {node.get(attr).lower() for node in root.iter() for attr in ("fill", "stroke")
                              if node.get(attr, "none") != "none"}
                    if style == "mono":
                        self.assertEqual(colors, {"#000000", "#ffffff"})
                    else:
                        self.assertTrue(any(c[1:3] != c[3:5] or c[3:5] != c[5:7] for c in colors))

    def test_live_candle_says_why_it_is_red_or_green(self):
        def live_title(code, commits):
            view = render.View(render.Market(snapshot([dict(row) for row in commits]), CONFIG), code)
            return render.candle_title(code, view.candles[-1])
        self.assertIn("so far (updates live): no commits yet", live_title("D", HISTORY))
        down = [commit("2026-10-20", 100, 10, "a"), commit("2026-10-29", 36, 50, "c")]
        self.assertIn("+36 / \u221250 lines (\u221214); red because more lines were deleted than added", live_title("W", down))
        self.assertIn("(+15); green because more lines were added than deleted", live_title("W", HISTORY))

    def test_tabs_and_range_share_one_row(self):
        self.assertLessEqual(len(render.VIEWS) * render.TAB_PCT + render.RANGE_PCT, 100)

    def test_a_watchlist_project_can_be_shown_as_a_wordmark(self):
        config = json.loads(json.dumps(CONFIG))
        project = config["projects"][0]
        del project["logo"]
        project["wordmark"] = {"light": "wordmark-light.png", "dark": "wordmark-dark.png"}
        render.check_config(config)
        files, _, _, _ = render.build(snapshot(HISTORY), config, "BASE/")
        for theme in ("light", "dark"):
            mark = base64.b64encode((self.logos / f"wordmark-{theme}.png").read_bytes()).decode()
            with self.subTest(theme=theme):
                self.assertIn(mark, files[f"w-project-0-{theme}.svg"])

    def test_an_empty_history_still_renders(self):
        files, readme, pages, _ = render.build(snapshot([]), CONFIG, "BASE/")
        self.assertIn("w-lh-title", readme)
        self.assertTrue(all(name.endswith(".svg") for name in files))


class ConfigTests(AssetFixtureTests):
    def test_banner_must_be_a_known_exchange_and_style(self):
        for key in ("profile_banner", "profile_banner_style"):
            for choice in ("", "unknown", "../other.svg", "https://example.com/banner.svg", None, [], {"file": "x.svg"}):
                with self.subTest(key=key, choice=choice), self.assertRaisesRegex(ValueError, key):
                    render.check_config({**CONFIG, key: choice})

    def test_unsafe_logo_or_link_is_refused(self):
        render.check_config(CONFIG)
        for change in ({"logo": "../README.md"}, {"logo": "missing.png"}, {"url": "javascript:alert(1)"}):
            config = json.loads(json.dumps(CONFIG))
            config["achievements"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                render.check_config(config)

    def test_a_missing_wordmark_is_refused(self):
        config = json.loads(json.dumps(CONFIG))
        config["projects"][0]["wordmark"] = {"light": "missing.png", "dark": "wordmark-dark.png"}
        with self.assertRaises(ValueError):
            render.check_config(config)

    def test_incomplete_or_malformed_wordmarks_are_refused_before_rendering(self):
        for wordmark in ({}, {"light": "wordmark-light.png"}, {"dark": "wordmark-dark.png"}, None,
                         "wordmark-light.png", {"light": "wordmark-light.png", "dark": None}):
            config = json.loads(json.dumps(CONFIG))
            config["projects"][0]["wordmark"] = wordmark
            with self.subTest(wordmark=wordmark), self.assertRaises(ValueError):
                render.check_config(config)

    def test_deleting_a_still_referenced_logo_is_refused(self):
        (self.logos / "fixture.png").unlink()
        with self.assertRaisesRegex(ValueError, "missing or unsafe logo"):
            render.check_config(CONFIG)


class LiveConfigTests(unittest.TestCase):
    def test_current_profile_references_existing_assets(self):
        render.check_config(json.loads((render.ROOT / "profile.json").read_text(encoding="utf-8")))


class MovingAverageTests(unittest.TestCase):
    def test_moving_averages_need_enough_candles(self):
        market = render.Market(snapshot([dict(row) for row in HISTORY]), CONFIG)
        weekly = render.View(market, "W")
        ma5, ma10 = weekly.moving_averages
        closes = [candle["close"] for candle in weekly.candles]
        self.assertEqual(len(ma5), len(closes))
        self.assertIsNone(ma5[3])
        self.assertAlmostEqual(ma5[-1], sum(closes[-5:]) / 5)
        self.assertAlmostEqual(ma10[-1], sum(closes[-10:]) / 10)
        self.assertEqual(render.View(market, "Y").moving_averages, [])


class MergedPrTests(unittest.TestCase):
    def test_own_repository_prs_count_but_stay_out_of_collaborations(self):
        data = snapshot([dict(row) for row in HISTORY])
        data["open_source"]["owned_repositories"] = [
            {"name": "Haoming9527/app", "merged_prs": 1, "url": "https://github.com/Haoming9527/app",
             "merged_at": ["2026-10-28T00:00:00Z"]}]
        market = render.Market(data, CONFIG)
        weekly = render.View(market, "W")
        self.assertEqual(weekly.index("prs")["value"], 3)
        self.assertEqual(weekly.index("prs")["delta"], 2)
        self.assertEqual(sum(market.events("prs", "other/project").values()), 2)


if __name__ == "__main__":
    unittest.main()
