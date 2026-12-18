"""Unit tests for .github/scripts/update_external_prs.py (standard library only)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET


REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / ".github" / "scripts" / "update_external_prs.py"
CONFIG_PATH = REPO_ROOT / "conf" / "oss-prs.json"

_SPEC = importlib.util.spec_from_file_location("update_external_prs", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
mod = importlib.util.module_from_spec(_SPEC)
import sys

sys.modules["update_external_prs"] = mod
_SPEC.loader.exec_module(mod)


def _make_node(
    *,
    repo: str,
    owner: str | None = None,
    is_private: bool | None = False,
    stars: int = 100,
    language: str | None = "Python",
    number: int = 1,
    title: str = "feat: sample pull request",
    merged_at: str | None = "2026-12-18T10:00:00Z",
    additions: int = 50,
    deletions: int = 10,
    changed_files: int = 3,
) -> dict:
    effective_owner = owner if owner is not None else repo.split("/")[0]
    repo_obj: dict = {
        "nameWithOwner": repo,
        "url": f"https://github.com/{repo}",
        "stargazerCount": stars,
        "primaryLanguage": {"name": language} if language else None,
        "owner": {"login": effective_owner},
    }
    if is_private is not None:
        repo_obj["isPrivate"] = is_private
    return {
        "number": number,
        "title": title,
        "url": f"https://github.com/{repo}/pull/{number}",
        "mergedAt": merged_at,
        "additions": additions,
        "deletions": deletions,
        "changedFiles": changed_files,
        "repository": repo_obj,
    }


def _realistic_nodes() -> list[dict]:
    return [
        _make_node(
            repo="THU-MAIC/OpenMAIC",
            stars=47841,
            language="TypeScript",
            number=2559,
            title="feat(web-tools): add Jina AI search and fetch providers",
            merged_at="2026-12-18T13:58:21Z",
            additions=1430,
            deletions=116,
            changed_files=55,
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=6504,
            title="unofficial-monash-report:0.2.0",
            merged_at="2026-11-30T14:01:36Z",
            additions=1749,
            deletions=0,
            changed_files=23,
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=6485,
            title="unofficial-monash-touying:1.1.0",
            merged_at="2026-11-26T10:11:40Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=6395,
            title="unofficial-monash-report:0.1.0",
            merged_at="2026-11-13T09:19:39Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=6388,
            title="unofficial-monash-touying:1.0.0",
            merged_at="2026-11-16T09:04:51Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=5185,
            title="scholia:0.1.0",
            merged_at="2026-07-03T09:08:59Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=4819,
            title="unofficial-monash-touying:0.1.2",
            merged_at="2026-05-12T15:51:19Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=4766,
            title="unofficial-monash-touying:0.1.1",
            merged_at="2026-05-05T14:15:58Z",
        ),
        _make_node(
            repo="typst/packages",
            stars=1064,
            language="Rust",
            number=4705,
            title="unofficial-monash-touying:0.1.0",
            merged_at="2026-04-27T20:15:29Z",
        ),
        _make_node(
            repo="Visterainer/aidea-zotero",
            stars=175,
            language="TypeScript",
            number=12,
            title="feat: support custom OpenAI-compatible endpoint as primary connection mode",
            merged_at="2026-04-08T15:08:33Z",
            additions=2056,
            deletions=308,
            changed_files=13,
        ),
    ]


class TestQueryAndDefensiveFiltering(unittest.TestCase):
    def test_hardcoded_search_query(self) -> None:
        self.assertEqual(
            mod.build_search_query("Eryc123Y"),
            "is:pr is:merged is:public author:Eryc123Y -user:Eryc123Y",
        )
        with self.assertRaises(ValueError):
            mod.build_search_query("Eryc123Y is:private")
        with self.assertRaises(ValueError):
            mod.build_search_query("")

    def test_filters_private_self_owned_unmerged_and_excluded(self) -> None:
        nodes = [
            _make_node(repo="org/public-ok", number=10, stars=500),
            # Duplicate of the valid PR should be deduplicated
            _make_node(repo="org/public-ok", number=10, stars=500),
            # Private repo must be rejected
            _make_node(repo="secret-org/confidential-repo", is_private=True, number=1),
            # Missing isPrivate flag must be rejected defensively
            _make_node(repo="secret-org/unknown-visibility", is_private=None, number=2),
            # Self-owned repo (exact and mixed case) must be rejected
            _make_node(repo="Eryc123Y/litscout", owner="Eryc123Y", number=3),
            _make_node(repo="eryc123y/personal-skills", owner="eryc123y", number=4),
            _make_node(repo="Eryc123Y/other", owner="SomeoneElse", number=5),
            # Unmerged PR must be rejected
            _make_node(repo="org/open-pr", merged_at=None, number=6),
            # Excluded repo must be rejected
            _make_node(repo="org/excluded-repo", number=7),
        ]
        result = mod.filter_external_public_prs(
            nodes, username="Eryc123Y", exclude_repos=["ORG/EXCLUDED-REPO"]
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].repo_full_name, "org/public-ok")
        self.assertEqual(result[0].number, 10)

    def test_pagination_collects_all_pages(self) -> None:
        pages = [
            {
                "data": {
                    "search": {
                        "issueCount": 2,
                        "pageInfo": {"hasNextPage": True, "endCursor": "cursor_1"},
                        "nodes": [_make_node(repo="org/one", number=1)],
                    }
                }
            },
            {
                "data": {
                    "search": {
                        "issueCount": 2,
                        "pageInfo": {"hasNextPage": False, "endCursor": "cursor_2"},
                        "nodes": [_make_node(repo="org/two", number=2)],
                    }
                }
            },
        ]
        seen_cursors: list[str | None] = []

        def fake_requester(_token: str, _query: str, variables: dict) -> dict:
            seen_cursors.append(variables.get("cursor"))
            return pages[len(seen_cursors) - 1]

        nodes = mod.fetch_merged_external_prs(
            "dummy-token", "Eryc123Y", requester=fake_requester
        )
        self.assertEqual(seen_cursors, [None, "cursor_1"])
        self.assertEqual(len(nodes), 2)


class TestAggregationAndCollapse(unittest.TestCase):
    def test_typst_packages_collapsed_and_counted_in_totals(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)

        self.assertEqual(summary.total_prs, 10)
        self.assertEqual(summary.total_repos, 3)
        self.assertEqual(summary.total_stars, 47841 + 1064 + 175)

        # Sorted strictly by stargazers_count descending
        self.assertEqual(
            [repo.repo_full_name for repo in summary.repos],
            ["THU-MAIC/OpenMAIC", "typst/packages", "Visterainer/aidea-zotero"],
        )

        typst_repo = summary.repos[1]
        self.assertTrue(typst_repo.is_collapsed)
        self.assertEqual(typst_repo.pr_count, 8)
        self.assertEqual(
            typst_repo.package_counts,
            (
                ("unofficial-monash-touying", 5),
                ("unofficial-monash-report", 2),
                ("scholia", 1),
            ),
        )

        desc = mod.describe_collapsed_repo(typst_repo)
        self.assertIn("3 Typst Universe packages", desc)
        self.assertIn("8 version releases", desc)

    def test_star_formatting(self) -> None:
        self.assertEqual(mod.format_stars(0), "0")
        self.assertEqual(mod.format_stars(175), "175")
        self.assertEqual(mod.format_stars(1064), "1.1k")
        self.assertEqual(mod.format_stars(47841), "47.8k")
        self.assertEqual(mod.format_stars(49080), "49.1k")
        self.assertEqual(mod.format_stars(1_250_000), "1.2M")


class TestSvgAndMarkdownRendering(unittest.TestCase):
    def test_svg_xml_validity_escaping_and_palette(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        nodes = _realistic_nodes()
        nodes.append(
            _make_node(
                repo="acme/xml&<test>",
                stars=50,
                language="C++",
                number=99,
                title='fix: handle <tag> & "quotes" \'single\' \u2014 and \x07ctrl',
                merged_at="2026-03-01T00:00:00Z",
            )
        )
        prs = mod.filter_external_public_prs(nodes, username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)

        day_svg = mod.render_svg(summary, "day", max_card_repos=cfg.max_card_repos)
        night_svg = mod.render_svg(summary, "night", max_card_repos=cfg.max_card_repos)

        # Must parse as strict XML
        day_root = ET.fromstring(day_svg)
        night_root = ET.fromstring(night_svg)
        self.assertTrue(day_root.tag.endswith("svg"))
        self.assertTrue(night_root.tag.endswith("svg"))

        # Palette alignment with conf/github-profile-3d-contrib.json
        for color in ("#ffffff", "#24292f", "#0969da"):
            self.assertIn(color, day_svg)
        for color in ("#0d1117", "#c9d1d9", "#58a6ff"):
            self.assertIn(color, night_svg)

        # Zero U+2014 em-dashes in SVG
        self.assertNotIn("\u2014", day_svg)
        self.assertNotIn("\u2014", night_svg)
        # Escaped special characters present
        self.assertIn("&amp;", day_svg)
        self.assertIn("&lt;tag&gt;", day_svg)

    def test_readme_section_collapses_typst_and_keeps_all_pr_links(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)
        section = mod.render_readme_section(summary)

        # Picture dark/light adaptive tags
        self.assertIn('srcset="assets/oss-prs-night.svg"', section)
        self.assertIn('srcset="assets/oss-prs-day.svg"', section)
        # Summary table has 3 repos (typst/packages collapsed to 1 row)
        summary_part, details_part = section.split("<details>", 1)
        self.assertEqual(summary_part.count("typst/packages"), 2)  # link text + url on 1 row
        self.assertIn("3 Typst Universe packages", summary_part)
        self.assertIn("8 version releases", summary_part)
        # Details table contains all 10 PR direct links
        self.assertIn("<summary>All 10 merged external pull requests</summary>", section)
        for pr in summary.all_prs:
            self.assertIn(pr.url, details_part)
        self.assertNotIn("\u2014", section)

    def test_idempotency_and_no_timestamps(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)

        day_1 = mod.render_svg(summary, "day", max_card_repos=cfg.max_card_repos)
        day_2 = mod.render_svg(summary, "day", max_card_repos=cfg.max_card_repos)
        night_1 = mod.render_svg(summary, "night", max_card_repos=cfg.max_card_repos)
        night_2 = mod.render_svg(summary, "night", max_card_repos=cfg.max_card_repos)
        self.assertEqual(day_1, day_2)
        self.assertEqual(night_1, night_2)

        template_readme = "Header\n\n<!-- OSS-PRS:START -->\nold\n<!-- OSS-PRS:END -->\n\nFooter\n"
        sec = mod.render_readme_section(summary)
        out_1 = mod.update_readme_markers(template_readme, sec)
        out_2 = mod.update_readme_markers(out_1, sec)
        self.assertEqual(out_1, out_2)

        with tempfile.TemporaryDirectory() as tmpdir:
            target = Path(tmpdir) / "card.svg"
            self.assertTrue(mod._write_if_changed(target, day_1))
            self.assertFalse(mod._write_if_changed(target, day_2))

    def test_privacy_private_repo_never_leaks_into_outputs(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        secret_name = "PrivateLab/top-secret-model-weights"
        nodes = _realistic_nodes() + [
            _make_node(
                repo=secret_name,
                is_private=True,
                stars=99999,
                number=777,
                title="secret architecture",
            ),
            _make_node(
                repo="Eryc123Y/my-private-notes",
                owner="Eryc123Y",
                is_private=False,
                stars=5,
                number=888,
                title="own repo pr",
            ),
        ]
        prs = mod.filter_external_public_prs(nodes, username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)

        day_svg = mod.render_svg(summary, "day")
        night_svg = mod.render_svg(summary, "night")
        readme_sec = mod.render_readme_section(summary)

        for output in (day_svg, night_svg, readme_sec):
            self.assertNotIn("top-secret-model-weights", output)
            self.assertNotIn("PrivateLab", output)
            self.assertNotIn("my-private-notes", output)

    def test_max_card_repos_and_empty_state(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        empty_summary = mod.aggregate_repositories([], cfg)
        empty_svg = mod.render_svg(empty_summary, "day")
        ET.fromstring(empty_svg)
        self.assertIn("No public external merged pull requests found.", empty_svg)

        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)
        capped_svg = mod.render_svg(summary, "day", max_card_repos=2)
        ET.fromstring(capped_svg)
        self.assertIn("+1 additional upstream repository listed below", capped_svg)

    def test_token_lookup_and_error_redaction(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                mod.get_auth_token()
            self.assertIn("GITHUB_TOKEN", str(ctx.exception))

        with mock.patch.dict(os.environ, {"GH_TOKEN": "ghp_secret_value"}, clear=True):
            self.assertEqual(mod.get_auth_token(), "ghp_secret_value")


if __name__ == "__main__":
    unittest.main()
