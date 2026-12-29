#!/usr/bin/env python3
"""
GridironOS weekly blind-test grader. Runs every Tuesday.

Grades the calls that were locked before kickoff against the final full-PPR points, for the breakout engine (breakout_engine.py)
and the projections (projection_model.py). Writes data/weekly_grades.json, which feeds the Accuracy tab, and logs the
player rows to Supabase (graded_results). Weeks locked by an older engine are skipped, never re-scored.
"""

import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import nflreadpy as nfl
import numpy as np
import pandas as pd
import requests

import breakout_engine


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


def safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return default
        if pd.isna(val):
            return default
        return float(val)
    except Exception:
        return default


def normalize_sb_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if u.lower().endswith("/rest/v1"):
        u = u[: -len("/rest/v1")]
    return u.rstrip("/")


def supabase_headers(sb_key: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    headers = {
        "apikey": sb_key,
        "Content-Type": "application/json",
        "User-Agent": "GridironOS-Grader/6.1",
    }
    if not sb_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {sb_key}"
    if extra:
        headers.update(extra)
    return headers


def last_lock_before_kickoff(rows: List[Dict[str, Any]], season: int, week: int) -> List[Dict[str, Any]]:
    """Players are locked up to three times a week. Grade each one once, on the last lock before their own game."""
    kick: Dict[str, pd.Timestamp] = {}
    try:
        g = nfl.load_schedules(seasons=[season]).to_pandas()
        g = g[g["week"] == week]
        when = pd.to_datetime(g["gameday"].astype(str) + " " + g["gametime"].fillna("13:00").astype(str)).dt.tz_localize("America/New_York")
        for t, h, a in zip(when, g["home_team"], g["away_team"]):
            kick[h] = kick[a] = t
    except Exception as exc:
        print(f"Warning: kickoff times unavailable ({exc})")
    best: Dict[str, Dict[str, Any]] = {}
    for r in rows:  # oldest lock first
        k = kick.get(str(r.get("team")))
        if k is None or pd.Timestamp(r["locked_at"]) < k:
            best[str(r["player_id"])] = r
    return list(best.values())


def fetch_locked_predictions(season: int, week: int) -> List[Dict[str, Any]]:
    """Fetch locked pre-kickoff predictions from Supabase, falling back to local weekly_radar.json."""
    sb_url = normalize_sb_url(os.getenv("SUPABASE_URL", ""))
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    if sb_url and sb_key:
        endpoint = f"{sb_url}/rest/v1/locked_predictions"
        params = {
            "season": f"eq.{season}",
            "week": f"eq.{week}",
            "engine_version": f"eq.{breakout_engine.ENGINE}",
            "select": "player_id,player_name,pos,team,opp,tier,proj_raw_json,locked_at",
            "order": "locked_at.asc",
        }
        try:
            r = requests.get(endpoint, headers=supabase_headers(sb_key), params=params, timeout=20)
            if r.status_code == 200:
                rows = r.json()
                if isinstance(rows, list) and rows:
                    rows = last_lock_before_kickoff(rows, season, week)
                    print(f"Loaded {len(rows)} locked predictions from Supabase for {season} Wk {week}.")
                    return rows
        except Exception as exc:
            print(f"Warning: Supabase fetch failed ({exc}); falling back to local radar JSON.")

    local_radar = DATA_DIR / "weekly_radar.json"
    if local_radar.exists():
        with open(local_radar, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if int(payload.get("week", 0)) == week:
            rows = []
            for p in payload.get("players", []):
                rows.append(
                    {
                        "player_id": p.get("id"),
                        "player_name": p.get("name"),
                        "pos": p.get("pos"),
                        "team": p.get("team"),
                        "opp": p.get("opp_team", p.get("opp")),
                        "proj_raw_json": {"bo": p.get("bo"), "year": p.get("year"), "model": p.get("model")},
                    }
                )
            print(f"Loaded {len(rows)} predictions from local weekly_radar.json for Wk {week}.")
            return rows

    return []


def push_graded_results(rows: List[Dict[str, Any]]) -> None:
    sb_url = normalize_sb_url(os.getenv("SUPABASE_URL", ""))
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not sb_url or not sb_key or not rows:
        return

    headers = supabase_headers(sb_key, {"Prefer": "resolution=ignore-duplicates"})
    endpoint = f"{sb_url}/rest/v1/graded_results"
    for i in range(0, len(rows), 100):
        chunk = rows[i : i + 100]
        r = requests.post(endpoint, headers=headers, json=chunk, timeout=20)
        if r.status_code not in (200, 201, 204):
            print(f"Supabase graded_results warning ({r.status_code}): {r.text[:200]}")


def save_local_grade_summary(season: int, week: int, rows: List[Dict[str, Any]], report: Dict[str, Any]) -> None:
    path = DATA_DIR / "weekly_grades.json"
    hist = {"season": season, "weeks": []}
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                hist = json.load(f)
        except Exception:
            pass

    if int(hist.get("season", season)) != season:
        hist = {"season": season, "weeks": []}
    weeks = [w for w in hist.get("weeks", []) if int(w.get("week", 0)) != week]
    weeks.append({"week": week, "rows": rows, "report": report})
    weeks.sort(key=lambda x: int(x.get("week", 0)))
    hist["season"] = season
    hist["updated_utc"] = dt.datetime.utcnow().isoformat() + "Z"
    hist["weeks"] = weeks

    with open(path, "w", encoding="utf-8") as f:
        json.dump(hist, f, separators=(",", ":"))


def main() -> None:
    parser = argparse.ArgumentParser(description="GridironOS weekly grader")
    parser.add_argument("--season", type=int, default=None, help="NFL season year (default: current)")
    parser.add_argument("--week", type=int, default=None, help="Completed NFL week to grade (default: current - 1)")
    args = parser.parse_args()

    season = args.season or int(nfl.get_current_season())
    week = args.week or max(1, int(nfl.get_current_week()) - 1)
    locked = [p for p in fetch_locked_predictions(season, week) if (p.get("proj_raw_json") or {}).get("bo")]
    if not locked:
        print(f"No calls from the current engine were locked for {season} Week {week}. Nothing to grade.")
        return
    stats = nfl.load_player_stats(seasons=[season], summary_level="week").to_pandas()
    stats = stats[(stats["week"] == week) & stats["position"].isin(breakout_engine.POS)]
    points = {str(i): round(safe_float(v), 1) for i, v in zip(stats["player_id"], stats["fantasy_points_ppr"])}
    if not points:
        print(f"No final stats for {season} Week {week} yet. Skipping.")
        return

    calls, proj, rows = [], [], []
    for p in locked:
        pid, pos = str(p["player_id"]), str(p["pos"])
        if pid not in points:
            continue
        pts, bo, m = points[pid], p["proj_raw_json"]["bo"], p["proj_raw_json"].get("model") or {}
        hit = pts >= breakout_engine.BOOM[pos]
        useful = pts >= breakout_engine.USEFUL[pos] and pts > (bo.get("avg") or 0)
        spike = pts >= breakout_engine.SPIKE.get(pos, 99)
        calls.append({"week": week, "pid": pid, "tier": bo["tier"], "hit": hit, "tier_hit": {"SURGE": spike, "FLEX": useful}.get(bo["tier"], hit), "light": bo.get("light")})
        if m:
            proj.append({"week": week, "position": pos, "ppr": pts, "proj": m["proj"], "lo": m["lo"], "hi": m["hi"], "solid": m["solid"], "sd": m["sd"],
                         "ppr_sea": np.nan if m.get("avg") is None else m["avg"]})
        rows.append({"season": season, "week": week, "engine_version": breakout_engine.ENGINE, "player_id": pid, "player_name": p.get("player_name", ""), "pos": pos,
                     "team": p.get("team", ""), "opp": p.get("opp") or "", "v31_score": bo["odds"],  # the database column keeps its first name; it holds the breakout odds
                     "actual_ppr": pts, "breakout_bar": breakout_engine.BOOM[pos], "is_flagged": bo["tier"] in ("SMASH", "FLAG"), "hit_breakout": bool(hit), "triggers": []})
    if not rows:
        print(f"None of the locked players have Week {week} stats.")
        return
    report = breakout_engine.report(pd.DataFrame(calls), {(week, c["pid"]): c["light"] for c in calls if c["light"]})[0]
    if proj:
        import projection_model
        slope = 1.7
        try:
            slope = float(json.loads((DATA_DIR / "weekly_radar.json").read_text(encoding="utf-8")).get("startsit_slope") or slope)
        except (OSError, ValueError):
            pass
        report = {**projection_model.summarize(pd.DataFrame(proj), slope)[0], **report}
    print(f"Week {week}: {len(rows)} players graded. " + ", ".join(f"{t} {report[t.lower() + '_hits']}/{report[t.lower()]}" for t in ("SMASH", "FLAG", "SURGE", "FLEX")))
    push_graded_results(rows)
    save_local_grade_summary(season, week, rows, report)


if __name__ == "__main__":
    main()
