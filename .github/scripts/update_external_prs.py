#!/usr/bin/env python3
"""Fetch public external merged pull requests and update profile SVG cards and README.

Uses only the Python 3 standard library and GitHub's GraphQL API with GITHUB_TOKEN
or GH_TOKEN. Never prints or logs authentication credentials.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import html
import http.client
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Iterable
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape as xml_escape

DEFAULT_USERNAME = "Eryc123Y"
DEFAULT_MAX_CARD_REPOS = 5
GITHUB_GRAPHQL_URL = "https://api.github.com/graphql"
START_MARKER = "<!-- OSS-PRS:START -->"
END_MARKER = "<!-- OSS-PRS:END -->"
REPO_ROOT = Path(__file__).resolve().parents[2]

USERNAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

GRAPHQL_SEARCH_QUERY = """
query($query: String!, $cursor: String) {
  search(query: $query, type: ISSUE, first: 100, after: $cursor) {
    issueCount
    pageInfo {
      hasNextPage
      endCursor
    }
    nodes {
      ... on PullRequest {
        number
        title
        url
        mergedAt
        additions
        deletions
        changedFiles
        repository {
          nameWithOwner
          url
          isPrivate
          visibility
          stargazerCount
          primaryLanguage {
            name
          }
          owner {
            login
          }
        }
      }
    }
  }
}
""".strip()

THEMES: dict[str, dict[str, str]] = {
    "day": {
        "bg": "#ffffff",
        "fg": "#24292f",
        "strong": "#0a3069",
        "weak": "#6e7781",
        "accent": "#0969da",
        "border": "#d0d7de",
        "surface": "#f6f8fa",
        "divider": "#eaeef2",
        "badge_bg": "#ddf4ff",
        "badge_fg": "#0969da",
        "pill_bg": "#eaeef2",
        "pill_fg": "#24292f",
        "merged": "#216e39",
        "star": "#9a6700",
    },
    "night": {
        "bg": "#0d1117",
        "fg": "#c9d1d9",
        "strong": "#58a6ff",
        "weak": "#8b949e",
        "accent": "#58a6ff",
        "border": "#30363d",
        "surface": "#161b22",
        "divider": "#21262d",
        "badge_bg": "#13233a",
        "badge_fg": "#58a6ff",
        "pill_bg": "#21262d",
        "pill_fg": "#c9d1d9",
        "merged": "#39d353",
        "star": "#e3b341",
    },
}


@dataclass(frozen=True)
class CollapseRule:
    label: str
    package_title_regex: str
    unit_singular: str = "package"
    unit_plural: str = "packages"
    release_singular: str = "release"
    release_plural: str = "releases"


@dataclass(frozen=True)
class Config:
    username: str = DEFAULT_USERNAME
    exclude_repos: tuple[str, ...] = ()
    max_card_repos: int = DEFAULT_MAX_CARD_REPOS
    collapse_repos: tuple[tuple[str, CollapseRule], ...] = ()

    def collapse_map(self) -> dict[str, CollapseRule]:
        return {repo.lower(): rule for repo, rule in self.collapse_repos}


@dataclass(frozen=True)
class PullRequest:
    repo_full_name: str
    repo_url: str
    owner: str
    stargazers_count: int
    language: str
    number: int
    title: str
    url: str
    merged_at: str
    additions: int
    deletions: int
    changed_files: int

    @property
    def merged_date(self) -> str:
        return self.merged_at[:10] if len(self.merged_at) >= 10 else self.merged_at


@dataclass(frozen=True)
class RepoAggregate:
    repo_full_name: str
    repo_url: str
    stargazers_count: int
    language: str
    prs: tuple[PullRequest, ...]
    is_collapsed: bool = False
    collapse_rule: CollapseRule | None = None
    package_counts: tuple[tuple[str, int], ...] = ()

    @property
    def pr_count(self) -> int:
        return len(self.prs)

    @property
    def latest_pr(self) -> PullRequest:
        return self.prs[0]

    @property
    def earliest_date(self) -> str:
        return min(pr.merged_date for pr in self.prs)

    @property
    def latest_date(self) -> str:
        return max(pr.merged_date for pr in self.prs)


@dataclass(frozen=True)
class ShowcaseSummary:
    username: str
    query: str
    total_prs: int
    total_repos: int
    total_stars: int
    repos: tuple[RepoAggregate, ...]
    all_prs: tuple[PullRequest, ...]


def _is_strict_int(value: Any) -> bool:
    """Return True only for genuine integers, excluding bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_non_negative_int(
    value: Any,
    field: str,
    *,
    default: int | None = None,
) -> int:
    """Validate a non-negative integer field while rejecting booleans."""
    if value is None:
        if default is not None:
            return default
        raise ValueError(f"{field} must be a non-negative integer")
    if not _is_strict_int(value) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer, got {value!r}")
    return value


def validate_github_url(url: str) -> str:
    """Validate that a URL strictly points to https://github.com/... without unsafe chars."""
    if not isinstance(url, str) or not url:
        raise ValueError("GitHub URL must be a non-empty string")
    if XML_CTRL_RE.search(url) or any(ch.isspace() for ch in url):
        raise ValueError(f"GitHub URL contains whitespace or control characters: {url!r}")
    if any(ch in url for ch in ('<', '>', '"', "'")):
        raise ValueError(f"GitHub URL contains unsafe characters: {url!r}")

    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "github.com":
        raise ValueError(f"URL must use https://github.com/: {url!r}")
    if not parts.path.startswith("/") or len(parts.path) <= 1:
        raise ValueError(f"GitHub URL must include a repository or PR path: {url!r}")
    return url


def markdown_url(url: str) -> str:
    """Validate a GitHub URL and percent-encode characters that can break Markdown links."""
    validated = validate_github_url(url)
    replacements = {
        "(": "%28",
        ")": "%29",
        "[": "%5B",
        "]": "%5D",
        "\\": "%5C",
        "`": "%60",
    }
    for src, dst in replacements.items():
        validated = validated.replace(src, dst)
    return validated


def build_search_query(username: str = DEFAULT_USERNAME) -> str:
    """Build the strictly scoped external public merged PR search query."""
    clean = username.strip()
    if not clean or not USERNAME_RE.match(clean):
        raise ValueError(f"Invalid GitHub username: {username!r}")
    return f"is:pr is:merged is:public author:{clean} -user:{clean}"


def load_config(config_path: Path | None) -> Config:
    """Load optional JSON configuration, falling back to safe defaults."""
    if config_path is None or not config_path.exists():
        return Config()

    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Configuration root must be a JSON object")

    username = str(raw.get("username", DEFAULT_USERNAME)).strip()
    build_search_query(username)

    raw_excludes = raw.get("exclude_repos", [])
    if not isinstance(raw_excludes, list):
        raise ValueError("exclude_repos must be a list of repository names")
    exclude_repos = tuple(str(item).strip() for item in raw_excludes if str(item).strip())

    raw_max_card = raw.get("max_card_repos", DEFAULT_MAX_CARD_REPOS)
    if not _is_strict_int(raw_max_card) or raw_max_card < 1:
        raise ValueError("max_card_repos must be an integer >= 1")
    max_card_repos = raw_max_card

    raw_collapse = raw.get("collapse_repos", {})
    if not isinstance(raw_collapse, dict):
        raise ValueError("collapse_repos must be an object keyed by owner/repo")

    collapse_items: list[tuple[str, CollapseRule]] = []
    for repo_name, rule_raw in raw_collapse.items():
        if not isinstance(rule_raw, dict):
            raise ValueError(f"collapse_repos[{repo_name!r}] must be an object")
        pattern = str(rule_raw.get("package_title_regex", r"^([^:]+):(.+)$"))
        re.compile(pattern)
        rule = CollapseRule(
            label=str(rule_raw.get("label", repo_name)),
            package_title_regex=pattern,
            unit_singular=str(rule_raw.get("unit_singular", "package")),
            unit_plural=str(rule_raw.get("unit_plural", "packages")),
            release_singular=str(rule_raw.get("release_singular", "release")),
            release_plural=str(rule_raw.get("release_plural", "releases")),
        )
        collapse_items.append((str(repo_name).strip(), rule))

    return Config(
        username=username,
        exclude_repos=exclude_repos,
        max_card_repos=max_card_repos,
        collapse_repos=tuple(collapse_items),
    )


def get_auth_token() -> str:
    """Read GitHub token from GITHUB_TOKEN or GH_TOKEN without logging it."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    token = token.strip()
    if not token:
        raise RuntimeError(
            "Missing GitHub authentication token: set GITHUB_TOKEN or GH_TOKEN"
        )
    return token


def _post_graphql(
    token: str,
    query: str,
    variables: dict[str, Any],
    *,
    timeout: int = 30,
    max_retries: int = 3,
) -> dict[str, Any]:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/vnd.github+json",
        "User-Agent": "Eryc123Y-external-pr-showcase",
    }

    last_error: Exception | None = None
    for attempt in range(1, max_retries + 1):
        req = urllib.request.Request(
            GITHUB_GRAPHQL_URL, data=payload, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8")
            parsed = json.loads(body)
            if "errors" in parsed and parsed["errors"]:
                messages = "; ".join(
                    str(err.get("message", "unknown GraphQL error"))
                    for err in parsed["errors"]
                )
                raise RuntimeError(f"GitHub GraphQL error: {messages}")
            return parsed
        except urllib.error.HTTPError as exc:
            status = exc.code
            if status in (429, 500, 502, 503, 504) and attempt < max_retries:
                last_error = exc
                time.sleep(float(attempt * 2))
                continue
            raise RuntimeError(f"GitHub API HTTP error: status {status}") from None
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            last_error = exc
            if attempt < max_retries:
                time.sleep(float(attempt * 2))
                continue
            raise RuntimeError(
                f"GitHub API network error after {max_retries} attempts: {type(exc).__name__}"
            ) from None

    raise RuntimeError(f"GitHub API request failed: {type(last_error).__name__}")


def fetch_merged_external_prs(
    token: str,
    username: str = DEFAULT_USERNAME,
    *,
    max_pages: int = 20,
    requester: Any = _post_graphql,
) -> list[dict[str, Any]]:
    """Fetch all paginated GraphQL PullRequest nodes, failing closed on malformed responses."""
    if not _is_strict_int(max_pages) or max_pages < 1:
        raise ValueError("max_pages must be an integer >= 1")

    search_query = build_search_query(username)
    nodes: list[dict[str, Any]] = []
    cursor: str | None = None
    seen_cursors: set[str] = set()

    for _ in range(max_pages):
        data = requester(
            token,
            GRAPHQL_SEARCH_QUERY,
            {"query": search_query, "cursor": cursor},
        )
        if not isinstance(data, dict):
            raise RuntimeError("Malformed GitHub GraphQL response: expected JSON object")
        payload_data = data.get("data")
        if not isinstance(payload_data, dict):
            raise RuntimeError("Malformed GitHub GraphQL response: missing 'data' object")
        search = payload_data.get("search")
        if not isinstance(search, dict):
            raise RuntimeError("Malformed GitHub GraphQL response: missing 'search' object")

        page_nodes = search.get("nodes")
        if not isinstance(page_nodes, list):
            raise RuntimeError("Malformed GitHub GraphQL response: missing 'nodes' list")
        for node in page_nodes:
            if node is None:
                continue
            if not isinstance(node, dict):
                raise RuntimeError("Malformed GitHub GraphQL response: node must be an object")
            if node:
                nodes.append(node)

        page_info = search.get("pageInfo")
        if not isinstance(page_info, dict):
            raise RuntimeError("Malformed GitHub GraphQL response: missing 'pageInfo' object")
        has_next_page = page_info.get("hasNextPage")
        if not isinstance(has_next_page, bool):
            raise RuntimeError("Malformed GitHub GraphQL response: 'hasNextPage' must be boolean")

        if not has_next_page:
            return nodes

        next_cursor = page_info.get("endCursor")
        if not isinstance(next_cursor, str) or not next_cursor.strip():
            raise RuntimeError(
                "Malformed GitHub GraphQL pagination: hasNextPage is true without valid endCursor"
            )
        if next_cursor == cursor or next_cursor in seen_cursors:
            raise RuntimeError(
                "Malformed GitHub GraphQL pagination: repeated endCursor detected"
            )
        seen_cursors.add(next_cursor)
        cursor = next_cursor

    raise RuntimeError(
        f"GitHub GraphQL pagination exceeded max_pages={max_pages} with remaining pages"
    )


def filter_external_public_prs(
    raw_nodes: Iterable[dict[str, Any]],
    username: str = DEFAULT_USERNAME,
    exclude_repos: Iterable[str] = (),
) -> list[PullRequest]:
    """Defensively filter out private repos, self-owned repos, unmerged PRs, and exclusions."""
    target_user = username.strip().lower()
    excluded = {repo.strip().lower() for repo in exclude_repos if repo.strip()}
    seen: set[tuple[str, int]] = set()
    filtered: list[PullRequest] = []

    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        repo = node.get("repository")
        if not isinstance(repo, dict):
            continue

        # Double defense: reject private/internal repos or missing visibility flags.
        if repo.get("isPrivate") is not False:
            continue
        visibility = repo.get("visibility")
        if not isinstance(visibility, str) or visibility.upper() != "PUBLIC":
            continue

        repo_full_name = str(repo.get("nameWithOwner") or "").strip()
        if "/" not in repo_full_name:
            continue

        owner_info = repo.get("owner")
        owner_login = (
            str(owner_info.get("login") or "").strip()
            if isinstance(owner_info, dict)
            else ""
        )
        prefix_owner = repo_full_name.split("/", 1)[0].strip()
        effective_owner = owner_login or prefix_owner

        # Double defense: reject self-owned repositories regardless of case.
        if (
            not effective_owner
            or effective_owner.lower() == target_user
            or prefix_owner.lower() == target_user
        ):
            continue

        if repo_full_name.lower() in excluded:
            continue

        merged_at = str(node.get("mergedAt") or "").strip()
        if not merged_at:
            continue

        number_raw = node.get("number")
        if not _is_strict_int(number_raw) or number_raw <= 0:
            continue

        raw_repo_url = repo.get("url")
        if raw_repo_url is None:
            candidate_repo_url = f"https://github.com/{repo_full_name}"
        elif isinstance(raw_repo_url, str):
            candidate_repo_url = raw_repo_url
        else:
            continue

        raw_pr_url = node.get("url")
        if raw_pr_url is None:
            candidate_pr_url = f"https://github.com/{repo_full_name}/pull/{number_raw}"
        elif isinstance(raw_pr_url, str):
            candidate_pr_url = raw_pr_url
        else:
            continue

        try:
            validated_repo_url = validate_github_url(candidate_repo_url)
            validated_pr_url = validate_github_url(candidate_pr_url)
            stars_raw = repo.get("stargazerCount", repo.get("stargazers_count", 0))
            stargazers_count = _parse_non_negative_int(
                stars_raw, "stargazerCount", default=0
            )
            additions = _parse_non_negative_int(
                node.get("additions"), "additions", default=0
            )
            deletions = _parse_non_negative_int(
                node.get("deletions"), "deletions", default=0
            )
            changed_files = _parse_non_negative_int(
                node.get("changedFiles"), "changedFiles", default=0
            )
        except ValueError:
            continue

        dedup_key = (repo_full_name.lower(), number_raw)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        primary_lang = repo.get("primaryLanguage")
        language = (
            str(primary_lang.get("name") or "").strip()
            if isinstance(primary_lang, dict)
            else ""
        )

        pr = PullRequest(
            repo_full_name=repo_full_name,
            repo_url=validated_repo_url,
            owner=effective_owner,
            stargazers_count=stargazers_count,
            language=language or "Other",
            number=number_raw,
            title=str(node.get("title") or "").strip(),
            url=validated_pr_url,
            merged_at=merged_at,
            additions=additions,
            deletions=deletions,
            changed_files=changed_files,
        )
        filtered.append(pr)

    return filtered


def aggregate_repositories(
    prs: Iterable[PullRequest],
    config: Config,
) -> ShowcaseSummary:
    """Aggregate filtered PRs by upstream repository, sorted by stargazers_count desc."""
    pr_list = list(prs)
    collapse_map = config.collapse_map()
    grouped: dict[str, list[PullRequest]] = {}
    for pr in pr_list:
        grouped.setdefault(pr.repo_full_name.lower(), []).append(pr)

    aggregates: list[RepoAggregate] = []
    for repo_key, repo_prs in grouped.items():
        sorted_prs = tuple(
            sorted(repo_prs, key=lambda item: (item.merged_at, item.number), reverse=True)
        )
        head = sorted_prs[0]
        stars = max(item.stargazers_count for item in sorted_prs)
        rule = collapse_map.get(repo_key)
        package_counts: tuple[tuple[str, int], ...] = ()
        is_collapsed = rule is not None

        if rule is not None:
            pattern = re.compile(rule.package_title_regex)
            counts: dict[str, int] = {}
            for item in sorted_prs:
                match = pattern.match(item.title.strip())
                if match and match.lastindex and match.lastindex >= 1:
                    pkg_name = match.group(1).strip()
                    if pkg_name:
                        counts[pkg_name] = counts.get(pkg_name, 0) + 1
            package_counts = tuple(
                sorted(counts.items(), key=lambda pair: (-pair[1], pair[0].lower()))
            )

        aggregates.append(
            RepoAggregate(
                repo_full_name=head.repo_full_name,
                repo_url=head.repo_url,
                stargazers_count=stars,
                language=head.language,
                prs=sorted_prs,
                is_collapsed=is_collapsed,
                collapse_rule=rule,
                package_counts=package_counts,
            )
        )

    aggregates.sort(
        key=lambda repo: (
            -repo.stargazers_count,
            -repo.pr_count,
            repo.repo_full_name.lower(),
        )
    )
    all_prs_sorted = tuple(
        sorted(
            pr_list,
            key=lambda item: (item.merged_at, item.repo_full_name.lower(), item.number),
            reverse=True,
        )
    )
    total_stars = sum(repo.stargazers_count for repo in aggregates)

    return ShowcaseSummary(
        username=config.username,
        query=build_search_query(config.username),
        total_prs=len(all_prs_sorted),
        total_repos=len(aggregates),
        total_stars=total_stars,
        repos=tuple(aggregates),
        all_prs=all_prs_sorted,
    )


def format_stars(count: int) -> str:
    """Format star counts compactly for SVG cards."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1_000:
        return f"{count / 1_000:.1f}k"
    return str(count)


def format_exact_number(count: int) -> str:
    return f"{count:,}"


def clean_display_text(text: str) -> str:
    """Normalize whitespace, strip illegal XML control chars, and avoid U+2014."""
    cleaned = XML_CTRL_RE.sub("", text)
    cleaned = cleaned.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = cleaned.replace("\u2014", " - ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _char_display_units(ch: str) -> float:
    """Estimate proportional horizontal display units for SVG text truncation."""
    ea = unicodedata.east_asian_width(ch)
    if ea in ("W", "F"):
        return 1.85
    if ch in "WM":
        return 1.2
    if ch.isupper():
        return 1.08
    if ch in "ilI1.,:;!'|()[]{} ":
        return 0.65
    return 1.0


def text_display_units(text: str) -> float:
    return sum(_char_display_units(ch) for ch in text)


def truncate_text(text: str, max_units: float) -> str:
    """Truncate text using visual width units so CJK/wide strings stay within bounds."""
    if max_units <= 0:
        return ""
    if text_display_units(text) <= max_units:
        return text
    ellipsis_units = text_display_units("...")
    if max_units <= ellipsis_units:
        out: list[str] = []
        used = 0.0
        for ch in text:
            w = _char_display_units(ch)
            if used + w > max_units:
                break
            out.append(ch)
            used += w
        return "".join(out)

    budget = max_units - ellipsis_units
    out = []
    used = 0.0
    for ch in text:
        w = _char_display_units(ch)
        if used + w > budget:
            break
        out.append(ch)
        used += w
    return "".join(out).rstrip() + "..."


def xml_text(text: str) -> str:
    return xml_escape(clean_display_text(text), {'"': "&quot;", "'": "&apos;"})


def markdown_cell(text: str) -> str:
    """Escape external text for safe HTML and GitHub Flavored Markdown table rendering."""
    escaped = html.escape(clean_display_text(text), quote=True)
    replacements = {
        "\\": "&#92;",
        "|": "&#124;",
        "`": "&#96;",
        "[": "&#91;",
        "]": "&#93;",
    }
    for src, dst in replacements.items():
        escaped = escaped.replace(src, dst)
    return escaped


def markdown_inline_code(text: str) -> str:
    """Render external inline code safely using HTML <code> with full entity escaping."""
    return f"<code>{markdown_cell(text)}</code>"


def describe_collapsed_repo(
    repo: RepoAggregate,
    *,
    include_names: bool = False,
    for_markdown: bool = False,
) -> str:
    rule = repo.collapse_rule
    if rule is None:
        return f"{repo.pr_count} merged PRs"

    release_word = rule.release_singular if repo.pr_count == 1 else rule.release_plural
    if repo.package_counts:
        pkg_total = len(repo.package_counts)
        unit_word = rule.unit_singular if pkg_total == 1 else rule.unit_plural
        if for_markdown:
            base = (
                f"{pkg_total} {markdown_cell(unit_word)} · "
                f"{repo.pr_count} {markdown_cell(release_word)}"
            )
        else:
            base = f"{pkg_total} {unit_word} · {repo.pr_count} {release_word}"
        if include_names:
            pkg_parts = [
                f"{markdown_inline_code(name)} ({count})"
                for name, count in repo.package_counts
            ]
            return f"{base}: {', '.join(pkg_parts)}"
        return base

    if for_markdown:
        return f"{markdown_cell(rule.label)} · {repo.pr_count} {markdown_cell(release_word)}"
    return f"{rule.label} · {repo.pr_count} {release_word}"


def _format_diff_stat(pr: PullRequest) -> str:
    return f"+{pr.additions:,} / -{pr.deletions:,}"


def render_svg(
    summary: ShowcaseSummary,
    theme_name: str,
    *,
    max_card_repos: int = DEFAULT_MAX_CARD_REPOS,
) -> str:
    """Render a deterministic, timestamp-free SVG overview card in light or dark theme."""
    if theme_name not in THEMES:
        raise ValueError(f"Unsupported theme: {theme_name!r}")
    t = THEMES[theme_name]

    width = 840
    pad_x = 28
    visible_repos = summary.repos[:max_card_repos]
    hidden_count = max(0, len(summary.repos) - len(visible_repos))

    header_bottom = 160
    row_height = 64
    rows_height = max(1, len(visible_repos)) * row_height
    extra_note_height = 24 if hidden_count > 0 else 0
    footer_height = 42
    height = header_bottom + rows_height + extra_note_height + footer_height

    tile_gap = 14
    tile_w = (width - (2 * pad_x) - (2 * tile_gap)) // 3  # 252
    tile_y = 66
    tile_h = 58

    kpis = [
        (format_exact_number(summary.total_prs), "EXTERNAL MERGED PRS"),
        (format_exact_number(summary.total_repos), "UPSTREAM REPOSITORIES"),
        (format_stars(summary.total_stars), "UPSTREAM STARS"),
    ]

    lines: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="External open-source pull requests by {xml_text(summary.username)}">',
        "  <defs>",
        "    <style>",
        "      .sans { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }",
        "      .mono { font-family: ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, monospace; }",
        "    </style>",
        "  </defs>",
        f'  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" '
        f'fill="{t["bg"]}" stroke="{t["border"]}" stroke-width="1"/>',
        # Header icon (git pull request merged) + title
        f'  <g transform="translate({pad_x}, 25)" fill="{t["accent"]}">',
        '    <path fill-rule="evenodd" d="M5 3.25a.75.75 0 1 1-1.5 0 .75.75 0 0 1 1.5 0Zm0 2.122a2.25 2.25 0 1 0-1.5 0v5.256a2.25 2.25 0 1 0 1.5 0V5.372ZM4.25 13.5a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Zm7.5-9.5a.75.75 0 1 0 0-1.5.75.75 0 0 0 0 1.5Zm.75 2.122a2.25 2.25 0 1 0-1.5 0v.878a2.25 2.25 0 0 1-2.25 2.25h-1.5v1.5h1.5a3.75 3.75 0 0 0 3.75-3.75v-.878Z"/>',
        "  </g>",
        f'  <text x="{pad_x + 24}" y="38" class="sans" font-size="16" font-weight="600" '
        f'fill="{t["fg"]}">External Open-Source Contributions</text>',
        f'  <text x="{width - pad_x}" y="38" text-anchor="end" class="sans" font-size="12" '
        f'fill="{t["weak"]}">Public Merged PRs · @{xml_text(summary.username)}</text>',
    ]

    # KPI tiles
    for idx, (value, label) in enumerate(kpis):
        tx = pad_x + idx * (tile_w + tile_gap)
        lines.extend(
            [
                f'  <rect x="{tx}" y="{tile_y}" width="{tile_w}" height="{tile_h}" rx="8" '
                f'fill="{t["surface"]}" stroke="{t["divider"]}" stroke-width="1"/>',
                f'  <text x="{tx + 16}" y="{tile_y + 29}" class="sans" font-size="22" '
                f'font-weight="700" fill="{t["strong"]}">{xml_text(value)}</text>',
                f'  <text x="{tx + 16}" y="{tile_y + 47}" class="sans" font-size="10.5" '
                f'font-weight="600" letter-spacing="0.5" fill="{t["weak"]}">{xml_text(label)}</text>',
            ]
        )

    # Section subheader
    lines.extend(
        [
            f'  <text x="{pad_x}" y="147" class="sans" font-size="10.5" font-weight="600" '
            f'letter-spacing="0.6" fill="{t["weak"]}">UPSTREAM REPOSITORIES</text>',
            f'  <text x="{width - pad_x}" y="147" text-anchor="end" class="sans" font-size="10.5" '
            f'font-weight="600" letter-spacing="0.6" fill="{t["weak"]}">SORTED BY STARS</text>',
            f'  <line x1="{pad_x}" y1="158" x2="{width - pad_x}" y2="158" '
            f'stroke="{t["divider"]}" stroke-width="1"/>',
        ]
    )

    if not visible_repos:
        lines.append(
            f'  <text x="{width // 2}" y="{header_bottom + 36}" text-anchor="middle" '
            f'class="sans" font-size="13" fill="{t["weak"]}">No public external merged pull requests found.</text>'
        )
    else:
        for idx, repo in enumerate(visible_repos):
            ry = header_bottom + idx * row_height
            if idx > 0:
                lines.append(
                    f'  <line x1="{pad_x}" y1="{ry}" x2="{width - pad_x}" y2="{ry}" '
                    f'stroke="{t["divider"]}" stroke-width="1"/>'
                )

            repo_display = truncate_text(clean_display_text(repo.repo_full_name), 38)
            pr_badge_text = f"{repo.pr_count} PR" if repo.pr_count == 1 else f"{repo.pr_count} PRs"
            lang_display = truncate_text(clean_display_text(repo.language), 14)
            stars_display = format_stars(repo.stargazers_count)

            # Row line 1: repo name (left), PR count pill, language, star icon + count (right)
            pill_w = 56 if len(pr_badge_text) <= 5 else 64
            pill_x = 560
            lines.extend(
                [
                    f'  <text x="{pad_x}" y="{ry + 25}" class="sans" font-size="14" '
                    f'font-weight="600" fill="{t["accent"]}">{xml_text(repo_display)}</text>',
                    f'  <rect x="{pill_x}" y="{ry + 11}" width="{pill_w}" height="20" rx="10" '
                    f'fill="{t["badge_bg"]}"/>',
                    f'  <text x="{pill_x + pill_w / 2:.1f}" y="{ry + 25}" text-anchor="middle" '
                    f'class="mono" font-size="11" font-weight="600" fill="{t["badge_fg"]}">{xml_text(pr_badge_text)}</text>',
                    f'  <text x="724" y="{ry + 25}" text-anchor="end" class="sans" '
                    f'font-size="12" fill="{t["weak"]}">{xml_text(lang_display)}</text>',
                    f'  <g transform="translate(744, {ry + 13}) scale(0.82)" fill="{t["star"]}">',
                    '    <path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z"/>',
                    "  </g>",
                    f'  <text x="{width - pad_x}" y="{ry + 25}" text-anchor="end" class="mono" '
                    f'font-size="12" font-weight="600" fill="{t["fg"]}">{xml_text(stars_display)}</text>',
                ]
            )

            # Row line 2: highlight text (left) + diff/date metadata (right)
            if repo.is_collapsed:
                left_detail = truncate_text(describe_collapsed_repo(repo), 72.0)
                if repo.earliest_date[:7] == repo.latest_date[:7]:
                    right_detail = repo.latest_date
                else:
                    right_detail = f"{repo.earliest_date[:7]} to {repo.latest_date[:7]}"
            else:
                lead = repo.latest_pr
                extra = f" (+{repo.pr_count - 1} more)" if repo.pr_count > 1 else ""
                left_raw = f"#{lead.number} {clean_display_text(lead.title)}{extra}"
                left_detail = truncate_text(left_raw, 76.0)
                right_detail = f"{_format_diff_stat(lead)} · {lead.merged_date}"

            lines.extend(
                [
                    f'  <text x="{pad_x}" y="{ry + 48}" class="sans" font-size="12" '
                    f'fill="{t["fg"]}">{xml_text(left_detail)}</text>',
                    f'  <text x="{width - pad_x}" y="{ry + 48}" text-anchor="end" class="mono" '
                    f'font-size="11" fill="{t["weak"]}">{xml_text(right_detail)}</text>',
                ]
            )

    footer_line_y = header_bottom + rows_height
    if hidden_count > 0:
        noun = "repository" if hidden_count == 1 else "repositories"
        lines.append(
            f'  <text x="{pad_x}" y="{footer_line_y + 15}" class="sans" font-size="11" '
            f'fill="{t["weak"]}">+{hidden_count} additional upstream {noun} listed below</text>'
        )
        footer_line_y += extra_note_height

    lines.extend(
        [
            f'  <line x1="{pad_x}" y1="{footer_line_y + 4}" x2="{width - pad_x}" y2="{footer_line_y + 4}" '
            f'stroke="{t["divider"]}" stroke-width="1"/>',
            f'  <text x="{pad_x}" y="{footer_line_y + 25}" class="mono" font-size="10.5" '
            f'fill="{t["weak"]}">{xml_text(summary.query)}</text>',
            f'  <text x="{width - pad_x}" y="{footer_line_y + 25}" text-anchor="end" class="sans" '
            f'font-size="10.5" fill="{t["weak"]}">Public external PRs only</text>',
            "</svg>",
        ]
    )

    return "\n".join(lines) + "\n"


def render_readme_section(
    summary: ShowcaseSummary,
    *,
    day_svg_rel: str = "assets/oss-prs-day.svg",
    night_svg_rel: str = "assets/oss-prs-night.svg",
) -> str:
    """Render the Markdown block between OSS-PRS:START and OSS-PRS:END."""
    day_attr = html.escape(day_svg_rel, quote=True)
    night_attr = html.escape(night_svg_rel, quote=True)
    lines: list[str] = [
        '<p align="center">',
        "  <picture>",
        f'    <source media="(prefers-color-scheme: dark)" srcset="{night_attr}">',
        f'    <source media="(prefers-color-scheme: light)" srcset="{day_attr}">',
        f'    <img alt="External open-source pull requests overview" src="{day_attr}">',
        "  </picture>",
        "</p>",
        "",
    ]

    if not summary.repos:
        lines.append("No public external merged pull requests found yet.")
        return "\n".join(lines)

    lines.extend(
        [
            "| Upstream Repository | Stars | Merged PRs | Highlights |",
            "|---|---:|---:|---|",
        ]
    )

    for repo in summary.repos:
        repo_link = f"[{markdown_cell(repo.repo_full_name)}]({markdown_url(repo.repo_url)})"
        stars_cell = format_exact_number(repo.stargazers_count)
        if repo.is_collapsed:
            highlight = describe_collapsed_repo(
                repo, include_names=True, for_markdown=True
            )
        else:
            lead = repo.latest_pr
            pr_link = f"[#{lead.number}]({markdown_url(lead.url)})"
            title_code = markdown_inline_code(lead.title)
            diff_note = (
                f"`{_format_diff_stat(lead)}`, {lead.changed_files} files, "
                f"{markdown_cell(lead.merged_date)}"
            )
            extra = f" (+{repo.pr_count - 1} more)" if repo.pr_count > 1 else ""
            highlight = f"{pr_link} {title_code} ({diff_note}){extra}"

        lines.append(f"| {repo_link} | {stars_cell} | {repo.pr_count} | {highlight} |")

    pr_word = "pull request" if summary.total_prs == 1 else "pull requests"
    lines.extend(
        [
            "",
            "<details>",
            f"<summary>All {summary.total_prs} merged external {pr_word}</summary>",
            "",
            "| Repository | PR | Title | Diff | Merged |",
            "|---|---|---|---|---|",
        ]
    )

    for pr in summary.all_prs:
        repo_link = f"[{markdown_cell(pr.repo_full_name)}]({markdown_url(pr.repo_url)})"
        pr_link = f"[#{pr.number}]({markdown_url(pr.url)})"
        title_cell = markdown_cell(pr.title)
        diff_cell = f"`{_format_diff_stat(pr)}`"
        lines.append(
            f"| {repo_link} | {pr_link} | {title_cell} | {diff_cell} | "
            f"{markdown_cell(pr.merged_date)} |"
        )

    lines.extend(["", "</details>"])
    return "\n".join(lines)


def update_readme_markers(readme_content: str, section_markdown: str) -> str:
    """Replace content strictly between unique OSS-PRS:START and OSS-PRS:END markers."""
    start_count = readme_content.count(START_MARKER)
    end_count = readme_content.count(END_MARKER)
    if start_count != 1 or end_count != 1:
        raise ValueError(
            f"README must contain exactly one {START_MARKER} and one {END_MARKER} marker "
            f"(found start={start_count}, end={end_count})"
        )

    start_idx = readme_content.find(START_MARKER)
    end_idx = readme_content.find(END_MARKER)
    if end_idx < start_idx:
        raise ValueError(
            f"README {END_MARKER} appears before {START_MARKER}"
        )

    if START_MARKER in section_markdown or END_MARKER in section_markdown:
        raise ValueError(
            "Rendered section markdown must not contain OSS-PRS boundary markers"
        )

    before = readme_content[: start_idx + len(START_MARKER)]
    after = readme_content[end_idx:]
    return f"{before}\n\n{section_markdown.strip()}\n\n{after}"


def resolve_readme_asset_relpath(asset_path: Path, readme_path: Path) -> str:
    """Return a POSIX path for asset_path relative to readme_path's directory."""
    readme_dir = readme_path.resolve().parent
    asset_abs = asset_path.resolve()
    rel = os.path.relpath(asset_abs, readme_dir)
    return Path(rel).as_posix()


def _write_if_changed(path: Path, content: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8")
    return True


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update external merged PR SVG cards and README section."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=REPO_ROOT / "conf" / "oss-prs.json",
        help="Path to optional JSON configuration file.",
    )
    parser.add_argument(
        "--readme",
        type=Path,
        default=REPO_ROOT / "README.md",
        help="Path to README.md containing OSS-PRS markers.",
    )
    parser.add_argument(
        "--day-svg",
        type=Path,
        default=REPO_ROOT / "assets" / "oss-prs-day.svg",
        help="Output path for light-theme SVG card.",
    )
    parser.add_argument(
        "--night-svg",
        type=Path,
        default=REPO_ROOT / "assets" / "oss-prs-night.svg",
        help="Output path for dark-theme SVG card.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and render without writing output files.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config(args.config)
    token = get_auth_token()

    raw_nodes = fetch_merged_external_prs(token, config.username)
    filtered_prs = filter_external_public_prs(
        raw_nodes,
        username=config.username,
        exclude_repos=config.exclude_repos,
    )
    summary = aggregate_repositories(filtered_prs, config)

    day_svg = render_svg(summary, "day", max_card_repos=config.max_card_repos)
    night_svg = render_svg(summary, "night", max_card_repos=config.max_card_repos)

    day_rel = resolve_readme_asset_relpath(args.day_svg, args.readme)
    night_rel = resolve_readme_asset_relpath(args.night_svg, args.readme)
    section_md = render_readme_section(
        summary, day_svg_rel=day_rel, night_svg_rel=night_rel
    )

    readme_original = args.readme.read_text(encoding="utf-8")
    readme_updated = update_readme_markers(readme_original, section_md)

    if args.dry_run:
        print(
            f"[dry-run] {summary.total_prs} external merged PRs across "
            f"{summary.total_repos} public repos ({summary.total_stars:,} upstream stars)"
        )
        return 0

    changed_files: list[str] = []
    if _write_if_changed(args.day_svg, day_svg):
        changed_files.append(str(args.day_svg))
    if _write_if_changed(args.night_svg, night_svg):
        changed_files.append(str(args.night_svg))
    if _write_if_changed(args.readme, readme_updated):
        changed_files.append(str(args.readme))

    status = ", ".join(changed_files) if changed_files else "no changes"
    print(
        f"Updated external PR showcase: {summary.total_prs} PRs, "
        f"{summary.total_repos} repos, {summary.total_stars:,} upstream stars ({status})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
