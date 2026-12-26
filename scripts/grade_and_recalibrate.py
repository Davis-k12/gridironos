#!/usr/bin/env python3
"""
GridironOS V6.1 — Automated Tuesday Grading & Accuracy Log
Compares locked pre-kickoff predictions in Supabase against actual NFL stats from nflreadpy
(strictly Zero PII — NFL player stats only) and writes data/accuracy_report.json.
"""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
from typing import Dict, List

import nflreadpy as nfl
import numpy as np
import requests


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

BREAKOUT_BAR = {"QB": 24.0, "RB": 18.0, "WR": 18.0, "TE": 14.0}


def main() -> None:
    parser = argparse.ArgumentParser(description="Grade prior week's locked blind predictions")
    parser.add_argument("--season", type=int, default=None)
    parser.add_argument("--week", type=int, default=None, help="Completed week to grade")
    args = parser.parse_args()

    season = args.season or int(nfl.get_current_season())
    completed_week = args.week or max(1, int(nfl.get_current_week()) - 1)

    sb_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    if sb_url.lower().endswith("/rest/v1"):
        sb_url = sb_url[: -len("/rest/v1")].rstrip("/")
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not sb_url or not sb_key:
        print("Supabase secrets not configured — skipping Tuesday cloud grading.")
        return

    headers = {
        "apikey": sb_key,
        "Content-Type": "application/json",
        "User-Agent": "GridironOS-Grader/6.1",
    }
    if not sb_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {sb_key}"

    r = requests.get(
        f"{sb_url}/rest/v1/locked_predictions?season=eq.{season}&week=eq.{completed_week}&select=*",
        headers=headers,
        timeout=25,
    )
    r.raise_for_status()
    preds: List[Dict] = r.json()
    if not preds:
        print(f"No locked predictions found in Supabase for {season} Week {completed_week}.")
        return

    pstats = nfl.load_player_stats(seasons=[season], summary_level="week").to_pandas()
    wk_actual = pstats[pstats["week"] == completed_week].copy()
    pts_col = "fantasy_points_ppr" if "fantasy_points_ppr" in wk_actual.columns else "fantasy_points"
    actual_map = dict(zip(wk_actual["player_id"].astype(str), wk_actual[pts_col].fillna(0.0).astype(float)))

    graded_rows = []
    flagged_hits = 0
    flagged_total = 0
    fade_hits = 0
    fade_total = 0

    for p in preds:
        pid = str(p["player_id"])
        if pid not in actual_map:
            continue
        actual_ppr = round(float(actual_map[pid]), 2)
        pos = p["pos"]
        bar = BREAKOUT_BAR.get(pos, 18.0)
        v31 = float(p["v31_score"])
        is_flagged = v31 >= 68.0
        hit_breakout = actual_ppr >= bar

        if is_flagged:
            flagged_total += 1
            if hit_breakout:
                flagged_hits += 1
        else:
            fade_total += 1
            if not hit_breakout:
                fade_hits += 1

        graded_rows.append(
            {
                "season": season,
                "week": completed_week,
                "engine_version": p.get("engine_version", "V3.1"),
                "player_id": pid,
                "player_name": p["player_name"],
                "pos": pos,
                "team": p["team"],
                "opp": p["opp"],
                "v31_score": v31,
                "actual_ppr": actual_ppr,
                "breakout_bar": bar,
                "is_flagged": is_flagged,
                "hit_breakout": hit_breakout,
                "triggers": p.get("triggers", []),
            }
        )

    if graded_rows:
        headers_upsert = {**headers, "Prefer": "resolution=merge-duplicates"}
        for i in range(0, len(graded_rows), 100):
            requests.post(
                f"{sb_url}/rest/v1/graded_results",
                headers=headers_upsert,
                json=graded_rows[i : i + 100],
                timeout=20,
            )

    summary = {
        "season": season,
        "graded_week": completed_week,
        "updated_utc": dt.datetime.utcnow().isoformat() + "Z",
        "total_graded": len(graded_rows),
        "flagged_total": flagged_total,
        "flagged_hits": flagged_hits,
        "flag_hit_rate_pct": round((flagged_hits / max(1, flagged_total)) * 100.0, 1),
        "fade_total": fade_total,
        "fade_hits": fade_hits,
        "fade_accuracy_pct": round((fade_hits / max(1, fade_total)) * 100.0, 1),
    }

    with open(DATA_DIR / "accuracy_report.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    print("Tuesday Grade Summary:", json.dumps(summary))


if __name__ == "__main__":
    main()
