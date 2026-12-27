#!/usr/bin/env python3
"""
GridironOS weekly self-tuning (runs every Tuesday after grading).

The model retrains on every finished game each time the radar is built. This step goes further and asks:
would a different recipe have predicted better? A challenger replaces the current recipe only if it wins
BLIND on both of the last two 8-week windows (each predicted using only games played before that window).
Every decision is logged in data/model_state.json, so a change can always be traced or undone.
"""

import argparse
import datetime as dt
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import numpy as np
import pandas as pd

import projection_model as pm

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
STATE_PATH = DATA_DIR / "model_state.json"
WINDOW = 8
MIN_GAIN = 0.003  # must cut the average miss by at least 0.3% in both windows


def load_state() -> Dict[str, Any]:
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
        state["recipe"] = {**pm.DEFAULT_RECIPE, **state.get("recipe", {})}
        return state
    except Exception:
        return {"recipe": dict(pm.DEFAULT_RECIPE), "log": []}


def week_index(d: pd.DataFrame) -> pd.Series:
    return d["season"] * 100 + d["week"]


def score_recipe(T: pd.DataFrame, recipe: Dict[str, Any], weeks: List[int]) -> Tuple[float, float]:
    """(average miss, start/sit % right) on `weeks`, trained only on games before them."""
    t = week_index(T)
    te = T[t.isin(weeks)].copy()
    te["proj"] = pm.predict_points(T[t < min(weeks)], te, recipe)
    te["sd"] = 1.0
    z, win = pm.pair_table(te)
    rel = te[te["ppr_sea"] >= 6]
    return float((rel["proj"] - rel["ppr"]).abs().mean()), float(((z > 0) == win).mean())


def tune(T: pd.DataFrame, recipe: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    weeks = sorted(week_index(T).unique())
    recent, earlier = weeks[-WINDOW:], weeks[-2 * WINDOW:-WINDOW]
    base = [score_recipe(T, recipe, recent), score_recipe(T, recipe, earlier)]
    best, best_gain, tried = recipe, 0.0, []
    for cand in pm.RECIPE_OPTIONS:
        if cand == recipe:
            continue
        got = [score_recipe(T, cand, recent), score_recipe(T, cand, earlier)]
        gains = [1 - got[k][0] / base[k][0] for k in (0, 1)]
        ok = min(gains) >= MIN_GAIN and all(got[k][1] >= base[k][1] - 0.002 for k in (0, 1))
        tried.append({"recipe": cand, "miss": [round(g[0], 3) for g in got], "beats_current": ok})
        if ok and sum(gains) / 2 > best_gain:
            best, best_gain = cand, sum(gains) / 2
    report = {
        "through": int(weeks[-1]), "promoted": best != recipe, "recipe": best,
        "current_miss": [round(b[0], 3) for b in base], "current_startsit": [round(100 * b[1], 1) for b in base],
        "gain_pct": round(100 * best_gain, 2), "tried": tried,
    }
    return best, report


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--season", type=int, default=None)
    args = ap.parse_args()
    import nflreadpy as nfl
    season = args.season or int(nfl.get_current_season())
    src = pm.load_sources(list(range(season - 7, season + 1)))
    T = pm.usable(pm.build_table(src["stats"], src["snaps"], src["sched"], src["inj"], src["opp"]))
    state = load_state()
    through = int(week_index(T).max())
    if state.get("log") and state["log"][-1].get("through") == through:
        print(f"Already tuned through {through}. Nothing new to learn.")
        return
    best, report = tune(T, state["recipe"])
    report["tested_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    state["recipe"] = best
    state["log"] = (state.get("log", []) + [report])[-30:]
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    print(f"Self-tuning through {through}: " + (f"promoted a new recipe ({report['gain_pct']}% smaller miss)." if report["promoted"] else "current recipe still best."))


if __name__ == "__main__":
    main()
