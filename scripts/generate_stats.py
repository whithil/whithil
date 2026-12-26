#!/usr/bin/env python3
"""Generate dark/light GitHub Overview and Top Languages SVG cards for the profile README.

Uses only Python 3 stdlib and queries GitHub's GraphQL API via `user(login: $login)`
so it works seamlessly with both `GITHUB_TOKEN` in GitHub Actions and `gh auth token` locally.
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import os
import pathlib
import subprocess
import urllib.request
from xml.sax.saxutils import escape

GRAPHQL_URL = "https://api.github.com/graphql"

QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    followers {
      totalCount
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      totalRepositoryContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      totalCount
      nodes {
        name
        stargazerCount
        forkCount
        releases {
          totalCount
        }
        languages(first: 10, orderBy: { field: SIZE, direction: DESC }) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""

THEMES = {
    "dark": {
        "bg_start": "#0d1117",
        "bg_end": "#161b22",
        "border": "#30363d",
        "title": "#f0f6fc",
        "text": "#c9d1d9",
        "muted": "#8b949e",
        "accent_orange": "#f97316",
        "accent_cyan": "#38bdf8",
        "accent_purple": "#a78bfa",
        "pill_bg": "#161b22",
        "bar_bg": "#21262d",
        "divider": "#21262d",
    },
    "light": {
        "bg_start": "#ffffff",
        "bg_end": "#f6f8fa",
        "border": "#d0d7de",
        "title": "#1f2328",
        "text": "#24292f",
        "muted": "#59636e",
        "accent_orange": "#ea580c",
        "accent_cyan": "#0284c7",
        "accent_purple": "#7c3aed",
        "pill_bg": "#f6f8fa",
        "bar_bg": "#eaeef2",
        "divider": "#d8dee4",
    },
}


def get_token() -> str:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        return token
    out = subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    if not out:
        raise RuntimeError("No GITHUB_TOKEN found and `gh auth token` returned empty.")
    return out


def fetch_profile_data(username: str, token: str) -> dict:
    payload = json.dumps({"query": QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "whithil-profile-stats-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data:
        raise RuntimeError(f"GraphQL errors: {data['errors']}")
    user = data.get("data", {}).get("user")
    if not user:
        raise RuntimeError(f"User '{username}' not found in GraphQL response.")
    return user


def compute_streaks(weeks: list[dict]) -> tuple[int, int]:
    days: list[tuple[dt.date, int]] = []
    for week in weeks:
        for d in week.get("contributionDays", []):
            days.append((dt.date.fromisoformat(d["date"]), int(d["contributionCount"])))
    days.sort(key=lambda item: item[0])

    longest = 0
    running = 0
    for _, count in days:
        if count > 0:
            running += 1
            if running > longest:
                longest = running
        else:
            running = 0

    today = dt.datetime.now(dt.timezone.utc).date()
    # Filter out future dates if any
    past_days = [(d, c) for d, c in days if d <= today]
    current = 0
    if past_days:
        idx = len(past_days) - 1
        # If today has 0 contributions, allow streak to continue from yesterday
        if past_days[idx][0] == today and past_days[idx][1] == 0:
            idx -= 1
        while idx >= 0 and past_days[idx][1] > 0:
            current += 1
            idx -= 1

    return current, longest


def compute_metrics(user: dict) -> tuple[dict, list[tuple[str, float, str]]]:
    repos_info = user["repositories"]
    nodes = repos_info.get("nodes", [])

    public_repos = int(repos_info.get("totalCount", len(nodes)))
    total_stars = sum(int(r.get("stargazerCount", 0)) for r in nodes)
    total_forks = sum(int(r.get("forkCount", 0)) for r in nodes)
    total_releases = sum(int(r.get("releases", {}).get("totalCount", 0)) for r in nodes)

    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    yearly_contribs = int(cal.get("totalContributions", 0))
    commits_and_prs = int(contrib.get("totalCommitContributions", 0)) + int(
        contrib.get("totalPullRequestContributions", 0)
    )
    current_streak, longest_streak = compute_streaks(cal.get("weeks", []))
    member_since = str(user.get("createdAt", "2016"))[:4]

    stats = {
        "public_repos": public_repos,
        "total_releases": total_releases,
        "yearly_contribs": yearly_contribs,
        "commits_and_prs": commits_and_prs,
        "stars_forks": f"{total_stars} / {total_forks}",
        "longest_streak": f"{longest_streak}d",
        "current_streak": f"{current_streak}d",
        "member_since": member_since,
    }

    lang_bytes: collections.Counter[str] = collections.Counter()
    lang_colors: dict[str, str] = {}
    for repo in nodes:
        for edge in repo.get("languages", {}).get("edges", []):
            size = int(edge.get("size", 0))
            node = edge.get("node", {})
            name = node.get("name")
            if name and size > 0:
                lang_bytes[name] += size
                if name not in lang_colors:
                    lang_colors[name] = node.get("color") or "#8b949e"

    total_bytes = sum(lang_bytes.values()) or 1
    sorted_langs = lang_bytes.most_common()
    top_langs: list[tuple[str, float, str]] = []
    if len(sorted_langs) <= 6:
        for name, size in sorted_langs:
            top_langs.append((name, (size / total_bytes) * 100.0, lang_colors.get(name, "#8b949e")))
    else:
        for name, size in sorted_langs[:5]:
            top_langs.append((name, (size / total_bytes) * 100.0, lang_colors.get(name, "#8b949e")))
        other_size = sum(size for _, size in sorted_langs[5:])
        top_langs.append(("Other", (other_size / total_bytes) * 100.0, "#8b949e"))

    return stats, top_langs


def render_stats_svg(stats: dict, theme_name: str) -> str:
    t = THEMES[theme_name]
    items = [
        ("Public Repos", str(stats["public_repos"]), t["accent_orange"]),
        ("Releases Shipped", str(stats["total_releases"]), t["accent_cyan"]),
        ("Contributions (1Y)", str(stats["yearly_contribs"]), t["accent_purple"]),
        ("Commits &amp; PRs", str(stats["commits_and_prs"]), t["accent_cyan"]),
        ("Best / Cur Streak", f"{stats['longest_streak']} / {stats['current_streak']}", t["accent_orange"]),
        ("Stars / Forks", stats["stars_forks"], t["accent_purple"]),
    ]

    cells_svg: list[str] = []
    for idx, (label, raw_val, dot_color) in enumerate(items):
        col = idx % 2
        row = idx // 2
        x = 22 + col * 204
        y = 58 + row * 42
        val = escape(raw_val)
        cells_svg.append(
            f'  <g transform="translate({x}, {y})">\n'
            f'    <rect x="0" y="0" width="192" height="34" rx="8" fill="{t["pill_bg"]}" stroke="{t["divider"]}" stroke-width="1" />\n'
            f'    <circle cx="13" cy="17" r="3.5" fill="{dot_color}" />\n'
            f'    <text x="24" y="21" class="sans" font-size="11.5" fill="{t["muted"]}">{label}</text>\n'
            f'    <text x="180" y="21" text-anchor="end" class="mono" font-size="12.5" font-weight="700" fill="{t["title"]}">{val}</text>\n'
            f'  </g>'
        )

    member_since = escape(stats["member_since"])
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 195" width="440" height="195" role="img" aria-label="Whithil GitHub Overview">
  <defs>
    <linearGradient id="stats-bg-{theme_name}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['bg_start']}" />
      <stop offset="100%" stop-color="{t['bg_end']}" />
    </linearGradient>
    <linearGradient id="stats-bar-{theme_name}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['accent_orange']}" />
      <stop offset="55%" stop-color="{t['accent_cyan']}" />
      <stop offset="100%" stop-color="{t['accent_purple']}" />
    </linearGradient>
    <clipPath id="stats-clip-{theme_name}">
      <rect x="0.5" y="0.5" width="439" height="194" rx="12" ry="12" />
    </clipPath>
  </defs>
  <style>
    .sans {{ font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, 'Inter', Helvetica, Arial, sans-serif; }}
    .mono {{ font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
  </style>
  <g clip-path="url(#stats-clip-{theme_name})">
    <rect width="440" height="195" fill="url(#stats-bg-{theme_name})" />
    <rect x="0" y="0" width="440" height="3" fill="url(#stats-bar-{theme_name})" />
    <text x="22" y="34" class="sans" font-size="15" font-weight="700" fill="{t['title']}">GitHub Overview</text>
    <text x="418" y="34" text-anchor="end" class="mono" font-size="11" fill="{t['muted']}">since {member_since}</text>
    <line x1="22" y1="45" x2="418" y2="45" stroke="{t['divider']}" stroke-width="1" />
{chr(10).join(cells_svg)}
  </g>
  <rect x="0.5" y="0.5" width="439" height="194" rx="12" ry="12" fill="none" stroke="{t['border']}" stroke-width="1" />
</svg>
"""


def render_langs_svg(top_langs: list[tuple[str, float, str]], theme_name: str) -> str:
    t = THEMES[theme_name]
    bar_x = 22
    bar_y = 60
    bar_w = 396.0
    bar_h = 11

    segments: list[str] = []
    cursor_x = float(bar_x)
    for i, (name, pct, color) in enumerate(top_langs):
        seg_w = (pct / 100.0) * bar_w
        if i == len(top_langs) - 1:
            seg_w = max(0.0, (bar_x + bar_w) - cursor_x)
        segments.append(
            f'    <rect x="{cursor_x:.2f}" y="{bar_y}" width="{seg_w:.2f}" height="{bar_h}" fill="{escape(color)}" />'
        )
        cursor_x += seg_w

    legend_svg: list[str] = []
    for idx, (name, pct, color) in enumerate(top_langs):
        col = idx % 2
        row = idx // 2
        x = 22 + col * 204
        y = 92 + row * 31
        legend_svg.append(
            f'  <g transform="translate({x}, {y})">\n'
            f'    <circle cx="6" cy="10" r="4.5" fill="{escape(color)}" />\n'
            f'    <text x="18" y="14" class="sans" font-size="12.5" font-weight="600" fill="{t["text"]}">{escape(name)}</text>\n'
            f'    <text x="186" y="14" text-anchor="end" class="mono" font-size="11.5" fill="{t["muted"]}">{pct:.1f}%</text>\n'
            f'  </g>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 440 195" width="440" height="195" role="img" aria-label="Whithil Top Languages">
  <defs>
    <linearGradient id="langs-bg-{theme_name}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['bg_start']}" />
      <stop offset="100%" stop-color="{t['bg_end']}" />
    </linearGradient>
    <linearGradient id="langs-bar-{theme_name}" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['accent_cyan']}" />
      <stop offset="55%" stop-color="{t['accent_purple']}" />
      <stop offset="100%" stop-color="{t['accent_orange']}" />
    </linearGradient>
    <clipPath id="langs-clip-{theme_name}">
      <rect x="0.5" y="0.5" width="439" height="194" rx="12" ry="12" />
    </clipPath>
    <clipPath id="progress-clip-{theme_name}">
      <rect x="{bar_x}" y="{bar_y}" width="{int(bar_w)}" height="{bar_h}" rx="5.5" ry="5.5" />
    </clipPath>
  </defs>
  <style>
    .sans {{ font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, 'Inter', Helvetica, Arial, sans-serif; }}
    .mono {{ font-family: 'JetBrains Mono', 'Fira Code', ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }}
  </style>
  <g clip-path="url(#langs-clip-{theme_name})">
    <rect width="440" height="195" fill="url(#langs-bg-{theme_name})" />
    <rect x="0" y="0" width="440" height="3" fill="url(#langs-bar-{theme_name})" />
    <text x="22" y="34" class="sans" font-size="15" font-weight="700" fill="{t['title']}">Top Languages</text>
    <text x="418" y="34" text-anchor="end" class="mono" font-size="11" fill="{t['muted']}">public repos</text>
    <line x1="22" y1="45" x2="418" y2="45" stroke="{t['divider']}" stroke-width="1" />
    <rect x="{bar_x}" y="{bar_y}" width="{int(bar_w)}" height="{bar_h}" rx="5.5" ry="5.5" fill="{t['bar_bg']}" />
    <g clip-path="url(#progress-clip-{theme_name})">
{chr(10).join(segments)}
    </g>
{chr(10).join(legend_svg)}
  </g>
  <rect x="0.5" y="0.5" width="439" height="194" rx="12" ry="12" fill="none" stroke="{t['border']}" stroke-width="1" />
</svg>
"""


def main() -> None:
    username = os.environ.get("GITHUB_USERNAME", "whithil").strip() or "whithil"
    token = get_token()
    user = fetch_profile_data(username, token)
    stats, top_langs = compute_metrics(user)

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    assets_dir = repo_root / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    for theme_name in ("dark", "light"):
        (assets_dir / f"stats-{theme_name}.svg").write_text(
            render_stats_svg(stats, theme_name), encoding="utf-8"
        )
        (assets_dir / f"langs-{theme_name}.svg").write_text(
            render_langs_svg(top_langs, theme_name), encoding="utf-8"
        )

    print(f"Generated stats & language SVGs for @{username}:")
    print(f"  Stats: {stats}")
    print(f"  Languages: {[(n, round(p, 1)) for n, p, _ in top_langs]}")


if __name__ == "__main__":
    main()
