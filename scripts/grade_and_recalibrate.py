#!/usr/bin/env python3
"""
GridironOS V6.1 — Weekly Blind-Test Grader & 6-Week Damped Recalibration Engine
Implements the "Sweet Spot" cadence:
  1. Every Week (Tuesday):
     - Grades locked pre-kickoff predictions against completed nflreadpy PPR actuals.
     - Computes MAE, positional bias, and Flag Hit Rate % (v31_score >= 68).
     - Logs Zero-PII graded rows to Supabase (`graded_results`) + `data/weekly_grades.json`.
  2. Every 6 Weeks (Weeks 6, 12, 18 — or --force-recalibrate):
     - Runs a damped (±5% max per cycle) challenger weight recalibration over the
       rolling 6-week graded window (minimum 250 graded player-weeks).
     - Writes a shadow-mode report to `data/recalibration_report.json` (never mutates
       live V3.1 weights without beating baseline MAE over 4+ weeks).
  3. Full-Season Audit (Week 18):
     - Marks `full_season_retrain_ready = True` with season-wide accuracy metrics.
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


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

RECALIBRATION_WEEKS = {6, 12, 18}
MIN_RECAL_SAMPLES = 250
MAX_DAMPED_SHIFT = 0.05  # +/- 5% cap per recalibration cycle
BOOM_BARS = {"QB": 24.0, "RB": 18.0, "WR": 18.0, "TE": 14.0}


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


def score_ppr_baseline(raw: Dict[str, Any]) -> float:
    """Compute standard Full-PPR (4pt Pass TD) expected points from proj_raw_json."""
    if not isinstance(raw, dict):
        return 0.0
    pts = (
        safe_float(raw.get("py")) * 0.04
        + safe_float(raw.get("ptd")) * 4.0
        + safe_float(raw.get("pi")) * -2.0
        + safe_float(raw.get("ry")) * 0.10
        + safe_float(raw.get("rtd")) * 6.0
        + safe_float(raw.get("re")) * 1.0
        + safe_float(raw.get("rcy")) * 0.10
        + safe_float(raw.get("rct")) * 6.0
        + safe_float(raw.get("fm")) * 0.55 * -2.0
    )
    return round(max(0.0, pts), 2)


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
            "select": "player_id,player_name,pos,team,opp,v31_score,tier,proj_raw_json,triggers,locked_at",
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
                        "v31_score": p.get("v31Score", 0.0),
                        "tier": p.get("tier", ""),
                        "proj_raw_json": {**p.get("raw", {}), **({"model": p["model"]} if p.get("model") else {})},
                        "triggers": p.get("triggers", []),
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


def fetch_rolling_graded_history(season: int, end_week: int, window: int = 6) -> List[Dict[str, Any]]:
    """Fetch last `window` weeks of graded results from Supabase or local history."""
    start_week = max(1, end_week - window + 1)
    sb_url = normalize_sb_url(os.getenv("SUPABASE_URL", ""))
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    if sb_url and sb_key:
        endpoint = f"{sb_url}/rest/v1/graded_results"
        params = {
            "season": f"eq.{season}",
            "week": f"gte.{start_week}",
            "select": "week,player_id,pos,v31_score,proj_ppr,actual_ppr,abs_error,hit_boom",
        }
        try:
            r = requests.get(endpoint, headers=supabase_headers(sb_key), params=params, timeout=20)
            if r.status_code == 200:
                rows = [x for x in r.json() if int(x.get("week", 0)) <= end_week]
                if rows:
                    return rows
        except Exception as exc:
            print(f"Warning: Could not pull rolling graded history from Supabase ({exc}).")

    local_path = DATA_DIR / "weekly_grades.json"
    if local_path.exists():
        with open(local_path, "r", encoding="utf-8") as f:
            hist = json.load(f)
        out: List[Dict[str, Any]] = []
        for wk_entry in hist.get("weeks", []):
            wk = int(wk_entry.get("week", 0))
            if start_week <= wk <= end_week:
                out.extend(wk_entry.get("rows", []))
        return out

    return []


def run_damped_recalibration(season: int, week: int, history: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute +/-5% max damped challenger multipliers per position over a 6-week window.
    Outputs in shadow mode so live V3.1 weights are never overwritten prematurely.
    """
    sample_count = len(history)
    if sample_count < MIN_RECAL_SAMPLES:
        return {
            "status": "SKIPPED_LOW_SAMPLE",
            "season": season,
            "week": week,
            "samples": sample_count,
            "min_required": MIN_RECAL_SAMPLES,
            "full_season_retrain_ready": week >= 18,
            "updated_utc": dt.datetime.utcnow().isoformat() + "Z",
        }

    df = pd.DataFrame(history)
    pos_adjustments: Dict[str, Dict[str, Any]] = {}
    for pos in ["QB", "RB", "WR", "TE"]:
        sub = df[df["pos"] == pos]
        if sub.empty:
            continue
        mean_proj = float(sub["proj_ppr"].mean())
        mean_act = float(sub["actual_ppr"].mean())
        mae = float(sub["abs_error"].mean())
        raw_ratio = (mean_act / mean_proj) if mean_proj > 0 else 1.0
        # Damped to +/- 5% max per 6-week cycle
        damped_mult = round(float(np.clip(raw_ratio, 1.0 - MAX_DAMPED_SHIFT, 1.0 + MAX_DAMPED_SHIFT)), 4)
        pos_adjustments[pos] = {
            "samples": int(len(sub)),
            "mae": round(mae, 2),
            "bias_pts": round(mean_act - mean_proj, 2),
            "challenger_multiplier": damped_mult,
        }

    report = {
        "status": "SHADOW_CHALLENGER_READY",
        "mode": "shadow_6wk_damped",
        "season": season,
        "week": week,
        "window_weeks": [max(1, week - 5), week],
        "samples": sample_count,
        "overall_mae": round(float(df["abs_error"].mean()), 2),
        "max_damped_shift": MAX_DAMPED_SHIFT,
        "promotion_rule": "Promote challenger only if it beats locked V3.1 MAE for 4+ consecutive weeks",
        "full_season_retrain_ready": week >= 18,
        "positional_challenger_weights": pos_adjustments,
        "updated_utc": dt.datetime.utcnow().isoformat() + "Z",
    }

    out_path = DATA_DIR / "recalibration_report.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)
    print(f"Wrote 6-week damped shadow recalibration report to {out_path} ({sample_count} samples).")
    return report


def save_local_grade_summary(season: int, week: int, summary: Dict[str, Any], rows: List[Dict[str, Any]], report: Optional[Dict[str, Any]] = None) -> None:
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
    weeks.append({"week": week, "summary": summary, "rows": rows, "report": report})
    weeks.sort(key=lambda x: int(x.get("week", 0)))
    hist["season"] = season
    hist["updated_utc"] = dt.datetime.utcnow().isoformat() + "Z"
    hist["weeks"] = weeks

    with open(path, "w", encoding="utf-8") as f:
        json.dump(hist, f, separators=(",", ":"))


def main() -> None:
    parser = argparse.ArgumentParser(description="GridironOS Weekly Grader & 6-Week Damped Recalibrator")
    parser.add_argument("--season", type=int, default=None, help="NFL season year (default: current)")
    parser.add_argument("--week", type=int, default=None, help="Completed NFL week to grade (default: current - 1)")
    parser.add_argument("--force-recalibrate", action="store_true", help="Force 6-week damped recalibration run")
    args = parser.parse_args()

    season = args.season or int(nfl.get_current_season())
    grade_week = args.week or max(1, int(nfl.get_current_week()) - 1)
    print(f"Grading GridironOS V3.1 locked predictions for Season {season}, Week {grade_week}...")

    locked = fetch_locked_predictions(season, grade_week)
    if not locked:
        print(f"No locked predictions found for Season {season} Week {grade_week}. Skipping grade.")
        return

    pstats = nfl.load_player_stats(seasons=[season], summary_level="week").to_pandas()
    wk_stats = pstats[(pstats["week"] == grade_week) & (pstats["position"].isin(["QB", "RB", "WR", "TE"]))].copy()
    if wk_stats.empty:
        print(f"No completed nflreadpy stats published yet for Season {season} Week {grade_week}. Skipping.")
        return

    pts_col = "fantasy_points_ppr" if "fantasy_points_ppr" in wk_stats.columns else "fantasy_points"
    actual_map = {str(r["player_id"]): round(safe_float(r.get(pts_col), 0.0), 1) for _, r in wk_stats.iterrows()}

    graded_rows: List[Dict[str, Any]] = []
    report_rows: List[Dict[str, Any]] = []
    flagged_total = 0
    flagged_hits = 0

    for pred in locked:
        pid = str(pred.get("player_id", ""))
        if pid not in actual_map:
            continue
        pos = str(pred.get("pos", "WR"))
        v31 = round(safe_float(pred.get("v31_score"), 0.0), 1)
        raw_line = pred.get("proj_raw_json") or {}
        model = raw_line.get("model") or {}
        proj_ppr = safe_float(model.get("proj")) if model else score_ppr_baseline(raw_line)
        if model and "rise_score" in model:
            report_rows.append(
                {
                    "week": grade_week, "position": pos, "ppr": actual_map[pid], "proj": proj_ppr, "lo": model["lo"], "hi": model["hi"],
                    "rise": model["rise_score"], "star": bool(model["star"]), "boom": model["boom"], "solid": model["solid"], "sd": model["sd"],
                    "ppr_sea": np.nan if model.get("avg") is None else model["avg"], "v31": v31,
                }
            )
        act_ppr = actual_map[pid]
        abs_err = round(abs(act_ppr - proj_ppr), 2)
        boom_bar = BOOM_BARS.get(pos, 18.0)
        hit_boom = bool(act_ppr >= boom_bar)

        if v31 >= 68.0:
            flagged_total += 1
            if hit_boom:
                flagged_hits += 1

        graded_rows.append(
            {
                "season": season,
                "week": grade_week,
                "engine_version": "V3.1",
                "player_id": pid,
                "player_name": pred.get("player_name", ""),
                "pos": pos,
                "team": pred.get("team", ""),
                "v31_score": v31,
                "proj_ppr": proj_ppr,
                "actual_ppr": act_ppr,
                "abs_error": abs_err,
                "hit_boom": hit_boom,
            }
        )

    if not graded_rows:
        print(f"No overlapping players between locked predictions and Wk {grade_week} actuals.")
        return

    mae = round(sum(r["abs_error"] for r in graded_rows) / len(graded_rows), 2)
    hit_rate = round((flagged_hits / flagged_total) * 100.0, 1) if flagged_total else 0.0
    summary = {
        "graded_players": len(graded_rows),
        "mae": mae,
        "flagged_total": flagged_total,
        "flagged_hits": flagged_hits,
        "flag_hit_rate_pct": hit_rate,
    }
    print(
        f"Week {grade_week} Grade Complete — {len(graded_rows)} players | "
        f"MAE: {mae} pts | Flag Hit Rate: {hit_rate}% ({flagged_hits}/{flagged_total})."
    )

    report = None
    if report_rows:
        import projection_model
        slope = 1.7
        try:
            with open(DATA_DIR / "weekly_radar.json", "r", encoding="utf-8") as f:
                slope = float(json.load(f).get("startsit_slope") or slope)
        except Exception:
            pass
        report = projection_model.summarize(pd.DataFrame(report_rows), slope)[0]
        print(
            f"V4 report card — flags {report['flag_hits']}/{report['flags']} | solid calls {report['solid_hits']}/{report['solid']} | "
            f"inside 90% range {report['in_range']}/{report['players']} | confident start/sits {report['sure_right']}/{report['sure']}"
        )

    push_graded_results(graded_rows)
    save_local_grade_summary(season, grade_week, summary, graded_rows, report)

    # Sweet-spot cadence: recalibrate only on Weeks 6, 12, 18 (or --force-recalibrate)
    if grade_week in RECALIBRATION_WEEKS or args.force_recalibrate:
        print(f"Week {grade_week} hits 6-week recalibration checkpoint — running damped shadow recalibration...")
        history = fetch_rolling_graded_history(season, grade_week, window=6)
        run_damped_recalibration(season, grade_week, history)
    else:
        next_cp = min([w for w in RECALIBRATION_WEEKS if w > grade_week], default=18)
        print(f"Weekly grade logged. Live V3.1 weights unchanged (next 6-week checkpoint: Week {next_cp}).")


if __name__ == "__main__":
    main()
