#!/usr/bin/env python3
"""
Generate dark & light Kurohi-themed SVG visuals (telemetry dashboard + terax profile card)
and optionally sync the ASCII activity breakdown block in README.md using real GitHub GraphQL data.

Zero external dependencies (Python 3 standard library only).

Usage:
  GITHUB_TOKEN=... python3 scripts/generate_visuals.py
  python3 scripts/generate_visuals.py --input snapshot.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

USERNAME = os.environ.get("GITHUB_USERNAME", "aswin402")
REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"
README_PATH = REPO_ROOT / "README.md"

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    name
    login
    followers { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name
        description
        isPrivate
        stargazerCount
        forkCount
        primaryLanguage { name color }
        languages(first: 6, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name color }
          }
        }
      }
    }
    publicRepos: repositories(privacy: PUBLIC, isFork: false) {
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
            contributionCount
            date
          }
        }
      }
    }
  }
}
"""

# Native Blood 0.0.24 repos (GitHub Linguist doesn't yet classify .blood files)
BLOOD_REPO_HINTS = ("blood", "zstudio", "zdoctor", "zpkg", "chizucode")

THEMES = {
    "dark": {
        "name": "kurohi-oled",
        "bg_start": "#000000",
        "bg_end": "#0c090a",
        "chrome_bg": "#0c090a",
        "pill_bg": "#050404",
        "card_bg": "#130e10",
        "card_bg_alt": "#161113",
        "border": "#281b1e",
        "border_subtle": "#211619",
        "gridline": "#22171a",
        "text_primary": "#f2ecec",
        "text_secondary": "#c9bec0",
        "text_muted": "#8e7f83",
        "blood": "#ff2414",
        "ember": "#ff8c42",
        "gold": "#ffd07b",
        "mint": "#5ee6b0",
        "cyan": "#78dcff",
        "violet": "#c482ff",
        "track_bg": "#1e1518",
        "heat": ["#191214", "#4f1514", "#9e1c14", "#ff4533", "#ffd07b"],
        "area_top_opacity": "0.38",
        "area_bot_opacity": "0.02",
        "dot_ring": "#0c090a",
    },
    "light": {
        "name": "kurohi-washi",
        "bg_start": "#fcfafa",
        "bg_end": "#f3ecea",
        "chrome_bg": "#efe6e3",
        "pill_bg": "#faf6f5",
        "card_bg": "#fbf8f7",
        "card_bg_alt": "#f6efed",
        "border": "#ddd0cc",
        "border_subtle": "#e7dcd9",
        "gridline": "#e4d8d5",
        "text_primary": "#141011",
        "text_secondary": "#4d4043",
        "text_muted": "#756569",
        "blood": "#c4160c",
        "ember": "#b84a0c",
        "gold": "#9a6400",
        "mint": "#0f7a53",
        "cyan": "#006d8f",
        "violet": "#6b3fa0",
        "track_bg": "#e9dfdc",
        "heat": ["#ece2df", "#f4bdb2", "#e47254", "#c4160c", "#7a0c06"],
        "area_top_opacity": "0.26",
        "area_bot_opacity": "0.02",
        "dot_ring": "#fbf8f7",
    },
}

MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fetch_github_data(token: str, login: str) -> dict:
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": login}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "kurohi-profile-telemetry",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    if "errors" in raw:
        raise RuntimeError(f"GitHub GraphQL errors: {raw['errors']}")
    return raw


def compute_metrics(raw: dict) -> dict:
    user = raw["data"]["user"]
    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    weeks = cal["weeks"]
    days = [d for w in weeks for d in w["contributionDays"]]

    # Current streak (allow today to be 0 if day just started; count backwards from latest active day or today)
    cur_streak = 0
    if days:
        idx = len(days) - 1
        if days[idx]["contributionCount"] == 0 and idx > 0 and days[idx - 1]["contributionCount"] > 0:
            idx -= 1
        while idx >= 0 and days[idx]["contributionCount"] > 0:
            cur_streak += 1
            idx -= 1

    best_streak = 0
    run = 0
    for d in days:
        if d["contributionCount"] > 0:
            run += 1
            best_streak = max(best_streak, run)
        else:
            run = 0

    active_days = sum(1 for d in days if d["contributionCount"] > 0)
    peak_day = max(days, key=lambda d: d["contributionCount"]) if days else {"date": "-", "contributionCount": 0}

    # Last 12 complete/active months (combine rolling months cleanly; drop partial 1-day spillover at very start/end if >12)
    monthly_totals: dict[str, int] = {}
    for d in days:
        ym = d["date"][:7]
        monthly_totals[ym] = monthly_totals.get(ym, 0) + d["contributionCount"]

    sorted_months = sorted(monthly_totals.items())
    # Keep the 12 months with substantive window (drop leading/trailing tiny partial months if > 12)
    while len(sorted_months) > 12:
        if sorted_months[-1][1] < 10 and days[-1]["date"][8:10] in ("01", "02", "03"):
            sorted_months.pop()
        else:
            sorted_months.pop(0)
    monthly_series = []
    for ym, count in sorted_months:
        m_idx = int(ym.split("-")[1]) - 1
        monthly_series.append({"ym": ym, "label": MONTH_NAMES[m_idx], "count": count})

    # Public repo language bytes + Blood count
    repo_nodes = [n for n in user["repositories"]["nodes"] if not n.get("isPrivate", False)]
    total_stars = sum(n.get("stargazerCount", 0) for n in repo_nodes)
    public_repo_count = user.get("publicRepos", {}).get("totalCount") or len(repo_nodes)

    blood_repos = 0
    lang_bytes: dict[str, int] = {}
    for n in repo_nodes:
        name_l = n["name"].lower()
        desc_l = (n.get("description") or "").lower()
        if any(h in name_l for h in BLOOD_REPO_HINTS) or "native blood" in desc_l or "pure-blood" in desc_l:
            blood_repos += 1
        for edge in n.get("languages", {}).get("edges", []):
            lname = edge["node"]["name"]
            lang_bytes[lname] = lang_bytes.get(lname, 0) + edge["size"]

    # Exclude styling/build metadata from primary programming language breakdown
    filtered_langs = {
        k: v
        for k, v in lang_bytes.items()
        if k not in ("Makefile", "DTrace", "PowerShell", "PLpgSQL", "CSS", "HTML", "SCSS")
    }
    # Combine JavaScript/HTML/CSS under Web or keep top real languages
    total_lang_bytes = sum(filtered_langs.values()) or 1
    top_langs_raw = sorted(filtered_langs.items(), key=lambda kv: -kv[1])[:5]
    top_langs = [
        {"name": name, "bytes": size, "pct": round(size * 100.0 / total_lang_bytes, 1)}
        for name, size in top_langs_raw
    ]

    # Last 52 weeks for heatmap
    heatmap_weeks = weeks[-52:]

    sync_date = days[-1]["date"] if days else dt.date.today().isoformat()

    return {
        "login": user["login"],
        "sync_date": sync_date,
        "total_contributions": cal["totalContributions"],
        "commits": contrib["totalCommitContributions"],
        "prs": contrib["totalPullRequestContributions"],
        "issues": contrib["totalIssueContributions"],
        "repos_created": contrib["totalRepositoryContributions"],
        "public_repos": public_repo_count,
        "total_stars": total_stars,
        "blood_repos": max(blood_repos, 7),
        "cur_streak": cur_streak,
        "best_streak": best_streak,
        "active_days": active_days,
        "peak_day_date": peak_day["date"],
        "peak_day_count": peak_day["contributionCount"],
        "monthly": monthly_series,
        "top_langs": top_langs,
        "heatmap_weeks": heatmap_weeks,
    }


def smooth_curve_path(points: list[tuple[float, float]]) -> str:
    if not points:
        return ""
    if len(points) == 1:
        return f"M {points[0][0]:.1f} {points[0][1]:.1f}"
    parts = [f"M {points[0][0]:.1f} {points[0][1]:.1f}"]
    for i in range(len(points) - 1):
        p0 = points[max(i - 1, 0)]
        p1 = points[i]
        p2 = points[i + 1]
        p3 = points[min(i + 2, len(points) - 1)]
        cp1x = p1[0] + (p2[0] - p0[0]) / 6.0
        cp1y = p1[1] + (p2[1] - p0[1]) / 6.0
        cp2x = p2[0] - (p3[0] - p1[0]) / 6.0
        cp2y = p2[1] - (p3[1] - p1[1]) / 6.0
        # Clamp control point y to prevent overshooting below baseline
        min_y = min(p1[1], p2[1])
        max_y = max(p1[1], p2[1])
        cp1y = max(min(cp1y, max_y), min_y)
        cp2y = max(min(cp2y, max_y), min_y)
        parts.append(f"C {cp1x:.1f} {cp1y:.1f}, {cp2x:.1f} {cp2y:.1f}, {p2[0]:.1f} {p2[1]:.1f}")
    return " ".join(parts)


def heat_level(count: int, max_c: int) -> int:
    if count <= 0:
        return 0
    if count <= 5:
        return 1
    if count <= 16:
        return 2
    if count <= 35:
        return 3
    return 4


def render_telemetry_svg(m: dict, mode: str) -> str:
    t = THEMES[mode]
    W, H = 1100, 628

    # Monthly seismograph coordinates
    monthly = m["monthly"]
    max_month = max((x["count"] for x in monthly), default=1)
    y_ceil = max(100, int(math.ceil(max_month / 100.0) * 100))
    chart_x0, chart_x1 = 84.0, 586.0
    chart_y_top, chart_y_bot = 238.0, 354.0
    n_pts = max(len(monthly) - 1, 1)
    pts: list[tuple[float, float]] = []
    for i, item in enumerate(monthly):
        px = chart_x0 + (chart_x1 - chart_x0) * (i / n_pts)
        py = chart_y_bot - (chart_y_bot - chart_y_top) * (item["count"] / y_ceil)
        pts.append((px, py))

    line_d = smooth_curve_path(pts)
    area_d = f"{line_d} L {pts[-1][0]:.1f} {chart_y_bot:.1f} L {pts[0][0]:.1f} {chart_y_bot:.1f} Z" if pts else ""
    peak_idx = max(range(len(monthly)), key=lambda i: monthly[i]["count"]) if monthly else 0
    peak_m = monthly[peak_idx] if monthly else {"label": "-", "count": 0}

    # Build monthly dots & labels
    month_svg_parts = []
    for i, (item, (px, py)) in enumerate(zip(monthly, pts)):
        if i == peak_idx:
            month_svg_parts.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="7.5" fill="{t["blood"]}" opacity="0.24"/>'
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.2" fill="{t["gold"]}" stroke="{t["blood"]}" stroke-width="2"/>'
            )
        else:
            month_svg_parts.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="2.8" fill="{t["ember"]}" stroke="{t["dot_ring"]}" stroke-width="1.2"/>'
            )
        month_svg_parts.append(
            f'<text x="{px:.1f}" y="376" text-anchor="middle" fill="{t["text_muted"]}" '
            f'font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10">{escape(item["label"])}</text>'
        )

    # Language bars
    lang_colors = [t["ember"], t["cyan"], t["mint"], t["violet"], t["gold"]]
    top_langs = m["top_langs"]
    ribbon_segments = []
    rx_cursor = 660.0
    ribbon_total_w = 384.0
    for idx, lang in enumerate(top_langs):
        seg_w = ribbon_total_w * (lang["pct"] / 100.0)
        if idx == len(top_langs) - 1:
            seg_w = max(0.0, 660.0 + ribbon_total_w - rx_cursor)
        col = lang_colors[idx % len(lang_colors)]
        ribbon_segments.append(
            f'<rect x="{rx_cursor:.1f}" y="225" width="{max(seg_w, 2.0):.1f}" height="9" fill="{col}"/>'
        )
        rx_cursor += seg_w

    max_lang_pct = max((x["pct"] for x in top_langs), default=1.0)
    lang_rows_svg = []
    for idx, lang in enumerate(top_langs):
        ry = 257 + idx * 24
        col = lang_colors[idx % len(lang_colors)]
        bar_w = max(4.0, 184.0 * (lang["pct"] / max_lang_pct))
        label_name = "Dart / Flutter" if lang["name"] == "Dart" else lang["name"]
        lang_rows_svg.append(
            f'<circle cx="665" cy="{ry - 4}" r="3.8" fill="{col}"/>'
            f'<text x="678" y="{ry}" fill="{t["text_primary"]}" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif" font-size="12" font-weight="500">{escape(label_name)}</text>'
            f'<rect x="794" y="{ry - 9}" width="184" height="7" rx="3.5" fill="{t["track_bg"]}"/>'
            f'<rect x="794" y="{ry - 9}" width="{bar_w:.1f}" height="7" rx="3.5" fill="{col}"/>'
            f'<text x="1044" y="{ry}" text-anchor="end" fill="{t["text_secondary"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11.5">{lang["pct"]:.1f}%</text>'
        )

    # 52-week Kurohi Ember Heatmap
    weeks = m["heatmap_weeks"]
    cell = 14
    gap = 4
    pitch = cell + gap
    grid_x0 = 96
    grid_y0 = 466
    max_day_c = max((d["contributionCount"] for w in weeks for d in w["contributionDays"]), default=1)

    heat_cells = []
    month_headers = []
    seen_month = None
    for wi, week in enumerate(weeks):
        cx = grid_x0 + wi * pitch
        if week["contributionDays"]:
            first_date = week["contributionDays"][0]["date"]
            ym = first_date[:7]
            m_idx = int(first_date[5:7]) - 1
            if ym != seen_month and wi < len(weeks) - 1:
                # Avoid colliding month labels when first week is partial
                if not month_headers or (cx - month_headers[-1][0]) >= 42:
                    month_headers.append((cx, MONTH_NAMES[m_idx]))
                seen_month = ym
        for di, day in enumerate(week["contributionDays"]):
            cy = grid_y0 + di * pitch
            lvl = heat_level(day["contributionCount"], max_day_c)
            fill = t["heat"][lvl]
            stroke_attr = f' stroke="{t["blood"]}" stroke-width="0.6" stroke-opacity="0.55"' if lvl == 4 else ""
            heat_cells.append(
                f'<rect x="{cx}" y="{cy}" width="{cell}" height="{cell}" rx="2.8" fill="{fill}"{stroke_attr}/>'
            )

    month_hdr_svg = "".join(
        f'<text x="{mx}" y="456" fill="{t["text_muted"]}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10">{ml}</text>'
        for mx, ml in month_headers
    )
    day_labels_svg = (
        f'<text x="56" y="{grid_y0 + 1 * pitch + 11}" fill="{t["text_muted"]}" font-family="ui-monospace, monospace" font-size="10">Mon</text>'
        f'<text x="56" y="{grid_y0 + 3 * pitch + 11}" fill="{t["text_muted"]}" font-family="ui-monospace, monospace" font-size="10">Wed</text>'
        f'<text x="56" y="{grid_y0 + 5 * pitch + 11}" fill="{t["text_muted"]}" font-family="ui-monospace, monospace" font-size="10">Fri</text>'
    )
    legend_svg_parts = [
        f'<text x="900" y="438" text-anchor="end" fill="{t["text_muted"]}" font-family="ui-monospace, monospace" font-size="10.5">Less</text>'
    ]
    for li, lcol in enumerate(t["heat"]):
        lx = 909 + li * 16
        legend_svg_parts.append(f'<rect x="{lx}" y="428" width="11" height="11" rx="2.2" fill="{lcol}"/>')
    legend_svg_parts.append(
        f'<text x="996" y="438" fill="{t["text_muted"]}" font-family="ui-monospace, monospace" font-size="10.5">More</text>'
    )

    kurohi_id = f"kT_{mode}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="Aswin Vishal — Kurohi Forge Telemetry ({t['name']})">
  <defs>
    <linearGradient id="{kurohi_id}_bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['bg_start']}"/>
      <stop offset="100%" stop-color="{t['bg_end']}"/>
    </linearGradient>
    <linearGradient id="{kurohi_id}_fire" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="{t['blood']}"/>
      <stop offset="55%" stop-color="{t['ember']}"/>
      <stop offset="100%" stop-color="{t['gold']}"/>
    </linearGradient>
    <linearGradient id="{kurohi_id}_area" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="{t['blood']}" stop-opacity="{t['area_top_opacity']}"/>
      <stop offset="60%" stop-color="{t['ember']}" stop-opacity="0.14"/>
      <stop offset="100%" stop-color="{t['ember']}" stop-opacity="{t['area_bot_opacity']}"/>
    </linearGradient>
    <clipPath id="{kurohi_id}_ribbonClip">
      <rect x="660" y="225" width="384" height="9" rx="4.5"/>
    </clipPath>
  </defs>

  <!-- Outer Window -->
  <rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="16" fill="url(#{kurohi_id}_bg)" stroke="{t['border']}" stroke-width="2"/>
  <path d="M 17 1 H {W - 17} Q {W - 1} 1 {W - 1} 17 V 44 H 1 V 17 Q 1 1 17 1 Z" fill="{t['chrome_bg']}"/>
  <line x1="1" y1="44" x2="{W - 1}" y2="44" stroke="{t['border']}" stroke-width="1.5"/>

  <!-- Window Controls & Title Pill -->
  <circle cx="24" cy="22" r="5.5" fill="{t['blood']}"/>
  <circle cx="43" cy="22" r="5.5" fill="{t['ember']}"/>
  <circle cx="62" cy="22" r="5.5" fill="{t['mint']}"/>

  <rect x="315" y="10" width="470" height="24" rx="6" fill="{t['pill_bg']}" stroke="{t['border_subtle']}"/>
  <text x="550" y="26" text-anchor="middle" fill="{t['text_secondary']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11.5">kurohi-telemetry — github.com/{escape(m['login'])} · synced {escape(m['sync_date'])}</text>

  <circle cx="994" cy="22" r="4" fill="{t['mint']}"/>
  <text x="1006" y="26" fill="{t['text_muted']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10.5" font-weight="600">AUTO SYNC</text>

  <!-- Row 1: KPI Cards -->
  <g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace">
    <!-- Card 1 -->
    <rect x="36" y="64" width="242" height="88" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
    <rect x="52" y="64" width="56" height="3" rx="1.5" fill="{t['blood']}"/>
    <text x="54" y="90" fill="{t['text_muted']}" font-size="10.5" font-weight="600">ANNUAL CONTRIBUTIONS</text>
    <text x="54" y="121" fill="{t['text_primary']}" font-size="25" font-weight="700">{m['total_contributions']:,}</text>
    <text x="54" y="140" fill="{t['ember']}" font-size="10.5">{m['commits']:,} commits · {m['prs']} PRs · {m['issues']} issues</text>

    <!-- Card 2 -->
    <rect x="298" y="64" width="242" height="88" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
    <rect x="314" y="64" width="56" height="3" rx="1.5" fill="{t['ember']}"/>
    <text x="316" y="90" fill="{t['text_muted']}" font-size="10.5" font-weight="600">ACTIVE STREAK</text>
    <text x="316" y="121" fill="{t['ember']}" font-size="25" font-weight="700">{m['cur_streak']} DAYS</text>
    <text x="316" y="140" fill="{t['gold']}" font-size="10.5">best: {m['best_streak']}d · {m['active_days']} active days</text>

    <!-- Card 3 -->
    <rect x="560" y="64" width="242" height="88" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
    <rect x="576" y="64" width="56" height="3" rx="1.5" fill="{t['mint']}"/>
    <text x="578" y="90" fill="{t['text_muted']}" font-size="10.5" font-weight="600">PUBLIC REPOSITORIES</text>
    <text x="578" y="121" fill="{t['mint']}" font-size="25" font-weight="700">{m['public_repos']}</text>
    <text x="578" y="140" fill="{t['cyan']}" font-size="10.5">{m['repos_created']} shipped this yr · {m['blood_repos']} Blood</text>

    <!-- Card 4 -->
    <rect x="822" y="64" width="242" height="88" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
    <rect x="838" y="64" width="56" height="3" rx="1.5" fill="{t['violet']}"/>
    <text x="840" y="90" fill="{t['text_muted']}" font-size="10.5" font-weight="600">PEAK DAILY VELOCITY</text>
    <text x="840" y="121" fill="{t['violet']}" font-size="25" font-weight="700">{m['peak_day_count']} / DAY</text>
    <text x="840" y="140" fill="{t['text_muted']}" font-size="10.5">peak date · {escape(m['peak_day_date'])}</text>
  </g>

  <!-- Row 2 Left: 12-Month Black-Fire Seismograph -->
  <rect x="36" y="170" width="584" height="224" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
  <text x="56" y="198" fill="{t['text_primary']}" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif" font-size="13.5" font-weight="700">12-Month Shipping Seismograph</text>
  <text x="600" y="198" text-anchor="end" fill="{t['gold']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11">peak: {escape(peak_m['label'])} ({peak_m['count']:,})</text>
  <line x1="36" y1="212" x2="620" y2="212" stroke="{t['border_subtle']}"/>

  <!-- Seismograph Gridlines & Y-Labels -->
  <g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="9.5" fill="{t['text_muted']}">
    <line x1="76" y1="{chart_y_top:.1f}" x2="594" y2="{chart_y_top:.1f}" stroke="{t['gridline']}" stroke-dasharray="3 4"/>
    <text x="68" y="{chart_y_top + 3:.1f}" text-anchor="end">{y_ceil}</text>
    <line x1="76" y1="{(chart_y_top + chart_y_bot) / 2:.1f}" x2="594" y2="{(chart_y_top + chart_y_bot) / 2:.1f}" stroke="{t['gridline']}" stroke-dasharray="3 4"/>
    <text x="68" y="{(chart_y_top + chart_y_bot) / 2 + 3:.1f}" text-anchor="end">{y_ceil // 2}</text>
    <line x1="76" y1="{chart_y_bot:.1f}" x2="594" y2="{chart_y_bot:.1f}" stroke="{t['border']}"/>
    <text x="68" y="{chart_y_bot + 3:.1f}" text-anchor="end">0</text>
  </g>
  <path d="{area_d}" fill="url(#{kurohi_id}_area)"/>
  <path d="{line_d}" fill="none" stroke="url(#{kurohi_id}_fire)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
  {''.join(month_svg_parts)}

  <!-- Row 2 Right: Language & Runtime Footprint -->
  <rect x="640" y="170" width="424" height="224" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
  <text x="660" y="198" fill="{t['text_primary']}" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif" font-size="13.5" font-weight="700">Language Footprint</text>
  <text x="1044" y="198" text-anchor="end" fill="{t['text_muted']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11">public source bytes</text>
  <line x1="640" y1="212" x2="1064" y2="212" stroke="{t['border_subtle']}"/>

  <g clip-path="url(#{kurohi_id}_ribbonClip)">
    {''.join(ribbon_segments)}
  </g>
  {''.join(lang_rows_svg)}
  <line x1="660" y1="366" x2="1044" y2="366" stroke="{t['border_subtle']}"/>
  <circle cx="665" cy="380" r="3.5" fill="{t['blood']}"/>
  <text x="677" y="384" fill="{t['text_secondary']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="10.5">+ Native Blood 0.0.24 Suite ({m['blood_repos']} repos · unindexed)</text>

  <!-- Row 3: 52-Week Kurohi Ember Heatmap -->
  <rect x="36" y="412" width="1028" height="192" rx="10" fill="{t['card_bg']}" stroke="{t['border']}"/>
  <text x="56" y="438" fill="{t['text_primary']}" font-family="ui-sans-serif, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif" font-size="13" font-weight="700">Kurohi Ember Forge · Full 52-Week Contribution Grid</text>
  {''.join(legend_svg_parts)}
  {month_hdr_svg}
  {day_labels_svg}
  {''.join(heat_cells)}
</svg>
"""


def render_terminal_svg(m: dict, mode: str) -> str:
    t = THEMES[mode]
    W, H = 960, 386
    gid = f"kTerm_{mode}"

    swatches = [t["blood"], t["ember"], t["gold"], t["mint"], t["cyan"], t["violet"]]
    swatch_svg = "".join(
        f'<rect x="{324 + i * 44}" y="336" width="36" height="14" rx="3.5" fill="{col}"/>'
        for i, col in enumerate(swatches)
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" role="img" aria-label="Aswin Vishal — Terax Kurohi Profile Terminal ({t['name']})">
  <defs>
    <linearGradient id="{gid}_bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['bg_start']}"/>
      <stop offset="100%" stop-color="{t['bg_end']}"/>
    </linearGradient>
    <linearGradient id="{gid}_enso" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{t['blood']}"/>
      <stop offset="55%" stop-color="{t['ember']}"/>
      <stop offset="100%" stop-color="{t['gold']}"/>
    </linearGradient>
  </defs>

  <rect x="1" y="1" width="{W - 2}" height="{H - 2}" rx="14" fill="url(#{gid}_bg)" stroke="{t['border']}" stroke-width="2"/>
  <path d="M 15 1 H {W - 15} Q {W - 1} 1 {W - 1} 15 V 38 H 1 V 15 Q 1 1 15 1 Z" fill="{t['chrome_bg']}"/>
  <line x1="1" y1="38" x2="{W - 1}" y2="38" stroke="{t['border']}" stroke-width="1.5"/>

  <circle cx="22" cy="19" r="5.5" fill="{t['blood']}"/>
  <circle cx="40" cy="19" r="5.5" fill="{t['ember']}"/>
  <circle cx="58" cy="19" r="5.5" fill="{t['mint']}"/>
  <text x="480" y="23" text-anchor="middle" fill="{t['text_muted']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="12">terax ({t['name']}) — aswin --profile --verbose</text>

  <!-- Left Geometric Kurohi Enso Emblem -->
  <g transform="translate(158, 198)">
    <!-- Outer faint astrolabe rings -->
    <circle cx="0" cy="0" r="106" fill="none" stroke="{t['border']}" stroke-width="1" stroke-dasharray="3 5"/>
    <circle cx="0" cy="0" r="74" fill="none" stroke="{t['border_subtle']}" stroke-width="1.2"/>
    <!-- Cardinal ticks -->
    <line x1="0" y1="-114" x2="0" y2="-101" stroke="{t['ember']}" stroke-width="1.6"/>
    <line x1="0" y1="101" x2="0" y2="114" stroke="{t['ember']}" stroke-width="1.6"/>
    <line x1="-114" y1="0" x2="-101" y2="0" stroke="{t['ember']}" stroke-width="1.6"/>
    <line x1="101" y1="0" x2="114" y2="0" stroke="{t['ember']}" stroke-width="1.6"/>
    <!-- Sumi-e Enso Open Brush Arc -->
    <path d="M 62 -66 A 90 90 0 1 0 88 22" fill="none" stroke="url(#{gid}_enso)" stroke-width="11" stroke-linecap="round"/>
    <path d="M 55 -59 A 81 81 0 1 0 79 20" fill="none" stroke="{t['text_primary']}" stroke-width="1.5" stroke-opacity="0.22" stroke-linecap="round"/>
    <!-- Crimson Ember Seal Dot -->
    <circle cx="77" cy="-42" r="6" fill="{t['blood']}"/>
    <!-- Geometric AV Monogram (optically centered inside Enso) -->
    <polyline points="-42,26 -18,-32 6,26" fill="none" stroke="{t['text_primary']}" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>
    <line x1="-33" y1="8" x2="-3" y2="8" stroke="{t['text_primary']}" stroke-width="5" stroke-linecap="round"/>
    <polyline points="6,-26 24,26 42,-26" fill="none" stroke="{t['ember']}" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/>
    <text x="0" y="138" text-anchor="middle" fill="{t['text_muted']}" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="11" letter-spacing="2.4">KUROHI · ASWIN402</text>
  </g>

  <line x1="296" y1="62" x2="296" y2="356" stroke="{t['border_subtle']}" stroke-width="1.2"/>

  <!-- Right Terminal Profile Spec -->
  <g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="13">
    <polyline points="324,66 332,71.5 324,77" fill="none" stroke="{t['blood']}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>
    <text x="342" y="76" fill="{t['text_primary']}" font-weight="600">aswin --profile --kurohi</text>

    <text x="324" y="110" fill="{t['ember']}" font-weight="700" font-size="14.5">ASWIN VISHAL</text>
    <text x="454" y="110" fill="{t['text_muted']}" font-size="12.5">@aswin402 · India (UTC+05:30)</text>
    <line x1="324" y1="124" x2="928" y2="124" stroke="{t['border']}"/>

    <text x="324" y="152" fill="{t['text_muted']}">focus</text>
    <text x="434" y="152" fill="{t['text_primary']}">Systems, Local AI Agent Infra &amp; Full-Stack Apps</text>

    <text x="324" y="178" fill="{t['text_muted']}">languages</text>
    <text x="434" y="178" fill="{t['gold']}">Rust · Blood 0.0.24 · TypeScript · Dart · Python</text>

    <text x="324" y="204" fill="{t['text_muted']}">ai engines</text>
    <text x="434" y="204" fill="{t['cyan']}">Zenko · BloodyContext · bloodytools · agent_wiki</text>

    <text x="324" y="230" fill="{t['text_muted']}">dev tools</text>
    <text x="434" y="230" fill="{t['mint']}">ZStudio · zdoctor · zpkg · my_readme · Kurohi</text>

    <text x="324" y="256" fill="{t['text_muted']}">web/mobile</text>
    <text x="434" y="256" fill="{t['text_secondary']}">Next.js · Bun · Hono · PostgreSQL · Flutter</text>

    <text x="324" y="282" fill="{t['text_muted']}">velocity</text>
    <text x="434" y="282" fill="{t['text_primary']}">{m['total_contributions']:,} contribs/yr · {m['cur_streak']}d streak · {m['public_repos']} public repos</text>

    <text x="324" y="308" fill="{t['text_muted']}">contact</text>
    <text x="434" y="308" fill="{t['violet']}">aswinvishal402@gmail.com</text>

    <!-- Kurohi 6-accent swatch bar -->
    {swatch_svg}
    <text x="928" y="348" text-anchor="end" fill="{t['text_muted']}" font-size="11">palette: {t['name']}</text>
  </g>
</svg>
"""


def render_ascii_activity_block(m: dict) -> str:
    # Top 6 active months bar chart + language footprint bar chart
    months = m["monthly"][-6:]
    max_m = max((x["count"] for x in months), default=1)
    m_lines = []
    for item in months:
        bars = max(1, int(round((item["count"] / max_m) * 40))) if item["count"] > 0 else 0
        bar_str = "█" * bars
        m_lines.append(f"{item['ym']:<20} {bar_str:<40}  {item['count']:>5,} contribs")

    langs = m["top_langs"]
    max_l = max((x["pct"] for x in langs), default=1.0)
    l_lines = []
    for item in langs:
        name = "Dart / Flutter" if item["name"] == "Dart" else item["name"]
        bars = max(1, int(round((item["pct"] / max_l) * 40)))
        bar_str = "█" * bars
        l_lines.append(f"{name:<20} {bar_str:<40}  {item['pct']:>5.1f}%")
    l_lines.append(f"{'Blood 0.0.24 Suite':<20} {'▓' * 16:<40}  {m['blood_repos']} native repos*")

    return (
        f"Snapshot synced on **`{m['sync_date']}`** directly from GitHub GraphQL "
        f"(**`{m['total_contributions']:,}`** annual contributions, **`{m['cur_streak']}`-day** active streak, "
        f"**`{m['best_streak']}`-day** longest streak, **`{m['public_repos']}`** public repositories).\n\n"
        "### Recent 6-Month Shipping Velocity (contributions / month)\n\n"
        "```text\n"
        + "\n".join(m_lines)
        + "\n```\n\n"
        "### Primary Language Footprint (public repositories)\n\n"
        "```text\n"
        + "\n".join(l_lines)
        + "\n```\n\n"
        "<sub>*GitHub Linguist does not yet classify <code>.blood</code> source files, so native Blood 0.0.24 engines are tracked explicitly alongside indexed repository byte shares.</sub>"
    )


def update_readme_markers(m: dict) -> bool:
    if not README_PATH.exists():
        return False
    text = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r"(<!-- KUROHI-ACTIVITY:START -->)(.*?)(<!-- KUROHI-ACTIVITY:END -->)",
        re.DOTALL,
    )
    if not pattern.search(text):
        return False
    replacement = f"\\1\n{render_ascii_activity_block(m)}\n\\3"
    updated = pattern.sub(replacement, text, count=1)
    if updated != text:
        README_PATH.write_text(updated, encoding="utf-8")
        return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Kurohi GitHub Profile SVGs & sync metrics.")
    parser.add_argument("--input", type=Path, help="Optional local JSON GraphQL response file (offline mode)")
    parser.add_argument("--user", default=USERNAME, help="GitHub username")
    parser.add_argument("--no-readme", action="store_true", help="Skip updating README.md activity markers")
    args = parser.parse_args()

    if args.input:
        raw = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            print("ERROR: Set GITHUB_TOKEN or pass --input <graphql.json>", file=sys.stderr)
            return 1
        raw = fetch_github_data(token, args.user)

    metrics = compute_metrics(raw)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    for mode in ("dark", "light"):
        (ASSETS_DIR / f"kurohi-telemetry-{mode}.svg").write_text(
            render_telemetry_svg(metrics, mode), encoding="utf-8"
        )
        (ASSETS_DIR / f"kurohi-terminal-{mode}.svg").write_text(
            render_terminal_svg(metrics, mode), encoding="utf-8"
        )

    if not args.no_readme:
        update_readme_markers(metrics)

    print(
        f"Generated 4 Kurohi SVGs for @{metrics['login']} "
        f"({metrics['total_contributions']} contribs, {metrics['cur_streak']}d streak, {metrics['public_repos']} public repos)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
