"""Unit tests for .github/scripts/update_external_prs.py (standard library only)."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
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
sys.modules["update_external_prs"] = mod
_SPEC.loader.exec_module(mod)


def _make_node(
    *,
    repo: str,
    owner: str | None = None,
    is_private: bool | None = False,
    visibility: str | None = "PUBLIC",
    stars: object = 100,
    language: str | None = "Python",
    number: object = 1,
    title: str = "feat: sample pull request",
    merged_at: str | None = "2026-12-18T10:00:00Z",
    additions: object = 50,
    deletions: object = 10,
    changed_files: object = 3,
    repo_url: str | None = None,
    pr_url: str | None = None,
) -> dict:
    effective_owner = owner if owner is not None else repo.split("/")[0]
    repo_obj: dict = {
        "nameWithOwner": repo,
        "url": repo_url if repo_url is not None else f"https://github.com/{repo}",
        "stargazerCount": stars,
        "primaryLanguage": {"name": language} if language else None,
        "owner": {"login": effective_owner},
    }
    if is_private is not None:
        repo_obj["isPrivate"] = is_private
    if visibility is not None:
        repo_obj["visibility"] = visibility
    return {
        "number": number,
        "title": title,
        "url": pr_url if pr_url is not None else f"https://github.com/{repo}/pull/{number}",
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

    def test_filters_private_visibility_self_owned_bools_urls_and_excluded(self) -> None:
        nodes = [
            _make_node(repo="org/public-ok", number=10, stars=500),
            # Duplicate of the valid PR should be deduplicated
            _make_node(repo="org/public-ok", number=10, stars=500),
            # Private repo must be rejected
            _make_node(repo="secret-org/confidential-repo", is_private=True, number=1),
            # Missing isPrivate flag must be rejected defensively
            _make_node(repo="secret-org/unknown-visibility", is_private=None, number=2),
            # Non-PUBLIC visibility must be rejected even if isPrivate is False
            _make_node(repo="secret-org/internal-repo", is_private=False, visibility="INTERNAL", number=11),
            _make_node(repo="secret-org/private-vis", is_private=False, visibility="PRIVATE", number=12),
            _make_node(repo="secret-org/missing-vis", is_private=False, visibility=None, number=13),
            # Self-owned repo (exact and mixed case) must be rejected
            _make_node(repo="Eryc123Y/litscout", owner="Eryc123Y", number=3),
            _make_node(repo="eryc123y/personal-skills", owner="eryc123y", number=4),
            _make_node(repo="Eryc123Y/other", owner="SomeoneElse", number=5),
            # Unmerged PR must be rejected
            _make_node(repo="org/open-pr", merged_at=None, number=6),
            # Excluded repo must be rejected
            _make_node(repo="org/excluded-repo", number=7),
            # Boolean values in integer fields must be rejected
            _make_node(repo="org/bool-num", number=True),
            _make_node(repo="org/bool-stars", number=14, stars=True),
            _make_node(repo="org/bool-add", number=15, additions=False),
            # Non-GitHub or malicious URLs must be rejected
            _make_node(repo="org/bad-repo-url", number=16, repo_url="https://evil.example/org/bad"),
            _make_node(repo="org/bad-pr-url", number=17, pr_url="javascript:alert(1)"),
            _make_node(repo="org/space-url", number=18, pr_url="https://github.com/org/space-url/pull/18 extra"),
            _make_node(repo="org/http-url", number=19, repo_url="http://github.com/org/http-url"),
        ]
        result = mod.filter_external_public_prs(
            nodes, username="Eryc123Y", exclude_repos=["ORG/EXCLUDED-REPO"]
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].repo_full_name, "org/public-ok")
        self.assertEqual(result[0].number, 10)

    def test_config_rejects_boolean_max_card_repos(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_cfg = Path(tmpdir) / "bad.json"
            bad_cfg.write_text(
                json.dumps({"username": "Eryc123Y", "max_card_repos": True}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                mod.load_config(bad_cfg)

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

    def test_pagination_fails_closed_on_malformed_responses(self) -> None:
        malformed_payloads = [
            {},
            {"data": None},
            {"data": {}},
            {"data": {"search": {"nodes": "not-a-list", "pageInfo": {"hasNextPage": False}}}},
            {"data": {"search": {"nodes": [], "pageInfo": None}}},
            {"data": {"search": {"nodes": [], "pageInfo": {"hasNextPage": "false"}}}},
            {"data": {"search": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": None}}}},
            {"data": {"search": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": "  "}}}},
        ]
        for payload in malformed_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(RuntimeError):
                    mod.fetch_merged_external_prs(
                        "dummy-token",
                        "Eryc123Y",
                        requester=lambda _t, _q, _v, p=payload: p,
                    )

    def test_pagination_fails_closed_on_repeated_cursor_or_max_pages(self) -> None:
        # Repeated cursor must fail closed
        repeated = [
            {"data": {"search": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": "c1"}}}},
            {"data": {"search": {"nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": "c1"}}}},
        ]
        idx = {"i": 0}

        def req_repeat(_t: str, _q: str, _v: dict) -> dict:
            res = repeated[idx["i"]]
            idx["i"] += 1
            return res

        with self.assertRaises(RuntimeError):
            mod.fetch_merged_external_prs("dummy-token", "Eryc123Y", requester=req_repeat)

        # Exceeding max_pages while hasNextPage=True must fail closed
        step = {"n": 0}

        def req_infinite(_t: str, _q: str, _v: dict) -> dict:
            step["n"] += 1
            return {
                "data": {
                    "search": {
                        "nodes": [],
                        "pageInfo": {"hasNextPage": True, "endCursor": f"cursor_{step['n']}"},
                    }
                }
            }

        with self.assertRaises(RuntimeError):
            mod.fetch_merged_external_prs(
                "dummy-token", "Eryc123Y", max_pages=3, requester=req_infinite
            )


class TestAggregationAndCollapse(unittest.TestCase):
    def test_typst_packages_collapsed_and_counted_in_totals(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)

        self.assertEqual(summary.total_prs, 10)
        self.assertEqual(summary.total_repos, 3)
        self.assertEqual(summary.total_stars, 47841 + 1064 + 175)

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
                repo="acme/xml-test",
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

        day_root = ET.fromstring(day_svg)
        night_root = ET.fromstring(night_svg)
        self.assertTrue(day_root.tag.endswith("svg"))
        self.assertTrue(night_root.tag.endswith("svg"))

        for color in ("#ffffff", "#24292f", "#0969da"):
            self.assertIn(color, day_svg)
        for color in ("#0d1117", "#c9d1d9", "#58a6ff"):
            self.assertIn(color, night_svg)

        self.assertNotIn("\u2014", day_svg)
        self.assertNotIn("\u2014", night_svg)
        self.assertIn("&amp;", day_svg)
        self.assertIn("&lt;tag&gt;", day_svg)

    def test_svg_wide_character_truncation_respects_display_width(self) -> None:
        wide_cjk = "中文宽字符测试标题" * 10
        truncated = mod.truncate_text(wide_cjk, 76.0)
        self.assertTrue(truncated.endswith("..."))
        self.assertLessEqual(mod.text_display_units(truncated), 76.5)

        wide_caps = "W" * 80
        truncated_caps = mod.truncate_text(wide_caps, 76.0)
        self.assertTrue(truncated_caps.endswith("..."))
        self.assertLess(len(truncated_caps), 76)

        normal_pr = "#12 feat: support custom OpenAI-compatible endpoint as primary connection mode"
        self.assertEqual(mod.truncate_text(normal_pr, 76.0), normal_pr)

    def test_readme_section_collapses_typst_and_keeps_all_pr_links(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        prs = mod.filter_external_public_prs(_realistic_nodes(), username=cfg.username)
        summary = mod.aggregate_repositories(prs, cfg)
        section = mod.render_readme_section(summary)

        self.assertIn('srcset="assets/oss-prs-night.svg"', section)
        self.assertIn('srcset="assets/oss-prs-day.svg"', section)
        summary_part, details_part = section.split("<details>", 1)
        self.assertEqual(summary_part.count("typst/packages"), 2)
        self.assertIn("3 Typst Universe packages", summary_part)
        self.assertIn("8 version releases", summary_part)
        self.assertIn("<summary>All 10 merged external pull requests</summary>", section)
        for pr in summary.all_prs:
            self.assertIn(pr.url, details_part)
        self.assertNotIn("\u2014", section)

    def test_adversarial_markdown_html_marker_and_url_escaping_and_idempotency(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        adversarial_title = (
            "fix: `code` | [evil](https://evil.test) \\ "
            "<!-- OSS-PRS:END --> <!-- OSS-PRS:START --> "
            "</details><img src=x onerror=alert(1)><script>alert(1)</script>"
        )
        adversarial_pkg_title = (
            "pkg`<!-- OSS-PRS:END --></details><img>[x]:0.1.0"
        )
        nodes = [
            _make_node(
                repo="org/repo(with-parens)",
                stars=500,
                number=42,
                title=adversarial_title,
                repo_url="https://github.com/org/repo(with-parens)",
                pr_url="https://github.com/org/repo(with-parens)/pull/42",
                merged_at="2026-12-18T12:00:00Z",
            ),
            _make_node(
                repo="typst/packages",
                stars=100,
                number=99,
                title=adversarial_pkg_title,
                merged_at="2026-12-17T12:00:00Z",
            ),
        ]
        prs = mod.filter_external_public_prs(nodes, username=cfg.username)
        self.assertEqual(len(prs), 2)
        summary = mod.aggregate_repositories(prs, cfg)
        section = mod.render_readme_section(summary)

        # No raw markers, HTML tags, or unescaped parentheses in link targets
        self.assertNotIn("<!-- OSS-PRS:START -->", section)
        self.assertNotIn("<!-- OSS-PRS:END -->", section)
        self.assertNotIn("<script>", section)
        self.assertNotIn("<img src=x", section)
        self.assertEqual(section.count("</details>"), 1)
        self.assertIn("&lt;!-- OSS-PRS:END --&gt;", section)
        self.assertIn("&lt;script&gt;", section)
        self.assertIn("&#96;code&#96;", section)
        self.assertIn("&#91;evil&#93;(https://evil.test)", section)
        self.assertIn("https://github.com/org/repo%28with-parens%29/pull/42", section)
        self.assertNotIn("(https://github.com/org/repo(with-parens)", section)

        # Updating README markers twice must stay strictly idempotent
        readme_tpl = "Top\n\n<!-- OSS-PRS:START -->\nold\n<!-- OSS-PRS:END -->\n\nBottom\n"
        once = mod.update_readme_markers(readme_tpl, section)
        twice = mod.update_readme_markers(once, section)
        self.assertEqual(once, twice)
        self.assertEqual(once.count("<!-- OSS-PRS:START -->"), 1)
        self.assertEqual(once.count("<!-- OSS-PRS:END -->"), 1)

    def test_update_readme_markers_rejects_duplicate_or_injected_markers(self) -> None:
        dup_start = "<!-- OSS-PRS:START -->\n<!-- OSS-PRS:START -->\n<!-- OSS-PRS:END -->"
        with self.assertRaises(ValueError):
            mod.update_readme_markers(dup_start, "safe")

        dup_end = "<!-- OSS-PRS:START -->\n<!-- OSS-PRS:END -->\n<!-- OSS-PRS:END -->"
        with self.assertRaises(ValueError):
            mod.update_readme_markers(dup_end, "safe")

        reversed_markers = "<!-- OSS-PRS:END -->\n<!-- OSS-PRS:START -->"
        with self.assertRaises(ValueError):
            mod.update_readme_markers(reversed_markers, "safe")

        valid_tpl = "<!-- OSS-PRS:START -->\n<!-- OSS-PRS:END -->"
        with self.assertRaises(ValueError):
            mod.update_readme_markers(valid_tpl, "injected <!-- OSS-PRS:END --> text")
        with self.assertRaises(ValueError):
            mod.update_readme_markers(valid_tpl, "injected <!-- OSS-PRS:START --> text")

    def test_validate_and_markdown_url_hardening(self) -> None:
        self.assertEqual(
            mod.markdown_url("https://github.com/org/repo(1)/pull/2"),
            "https://github.com/org/repo%281%29/pull/2",
        )
        for bad_url in (
            "",
            "http://github.com/org/repo",
            "https://evil.com/org/repo",
            "https://github.com.evil.com/org/repo",
            "https://github.com/",
            "https://github.com/org/repo with space",
            "https://github.com/org/repo\nline2",
            "javascript:alert(1)",
            "https://github.com/org/<repo>",
        ):
            with self.subTest(bad_url=bad_url):
                with self.assertRaises(ValueError):
                    mod.markdown_url(bad_url)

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

    def test_cli_absolute_paths_relativized_against_readme_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir) / "repo"
            readme = root / "README.md"
            day_svg = root / "assets" / "oss-prs-day.svg"
            night_svg = root / "assets" / "oss-prs-night.svg"
            root.mkdir(parents=True)
            readme.write_text("<!-- OSS-PRS:START -->\n<!-- OSS-PRS:END -->\n", encoding="utf-8")

            self.assertEqual(
                mod.resolve_readme_asset_relpath(day_svg, readme),
                "assets/oss-prs-day.svg",
            )
            self.assertEqual(
                mod.resolve_readme_asset_relpath(night_svg, readme),
                "assets/oss-prs-night.svg",
            )

    def test_privacy_private_repo_never_leaks_into_outputs(self) -> None:
        cfg = mod.load_config(CONFIG_PATH)
        secret_name = "PrivateLab/top-secret-model-weights"
        nodes = _realistic_nodes() + [
            _make_node(
                repo=secret_name,
                is_private=True,
                visibility="PRIVATE",
                stars=99999,
                number=777,
                title="secret architecture",
            ),
            _make_node(
                repo="Eryc123Y/my-private-notes",
                owner="Eryc123Y",
                is_private=False,
                visibility="PUBLIC",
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
