#!/usr/bin/env python3
"""
GridironOS V6.1 — Automated Full-League Breakout Radar Pipeline
Pulls live NFL data for all 32 teams via nflreadpy (~300-450 active QB/RB/WR/TE),
adds the breakout calls (breakout_engine.py) and the projections (projection_model.py),
and writes:
  - data/weekly_radar.json        (read by index.html)
  - data/breakout_year.json       (Breakout Year badges, read by the draft rooms)
  - data/accuracy.json            (report card)
  - data/sleeper_players_min.json (lightweight active player ID map)
Optionally locks immutable pre-kickoff snapshots into Supabase (Zero PII).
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


def safe_int(val: Any, default: int = 0) -> int:
    return int(round(safe_float(val, float(default))))


def compute_team_vegas_and_opponents(schedules: pd.DataFrame, target_week: int) -> Dict[str, Dict[str, Any]]:
    """Extract Week N opponent, game day/slate ('thufri' or 'satmon'), and Vegas implied totals."""
    wk_games = schedules[schedules["week"] == target_week].copy()
    mapping: Dict[str, Dict[str, Any]] = {}

    for _, g in wk_games.iterrows():
        home = str(g.get("home_team", "") or "").upper()
        away = str(g.get("away_team", "") or "").upper()
        if not home or not away:
            continue

        total = safe_float(g.get("total_line"), 44.5)
        # In nflverse schedules, spread_line > 0 means home is favored by spread_line
        spread = safe_float(g.get("spread_line"), 0.0)
        home_imp = round(float(np.clip((total + spread) / 2.0, 12.0, 36.0)), 1)
        away_imp = round(float(np.clip((total - spread) / 2.0, 12.0, 36.0)), 1)

        weekday = str(g.get("weekday", "") or "")
        gameday = str(g.get("gameday", "") or "")
        gametime = str(g.get("gametime", "") or "")
        # Exact keys expected by index.html slateFilter ("thufri" vs "satmon")
        slate = "thufri" if weekday in ("Thursday", "Friday") else "satmon"

        try:
            kick = pd.Timestamp(f"{gameday} {gametime}").tz_localize("America/New_York").tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            kick = ""

        mapping[home] = {
            "opp_team": away,
            "opp_label": f"vs {away}",
            "home_away": "vs",
            "implied": home_imp,
            "ou": round(total, 1),
            "slate": slate,
            "kickoff": f"{weekday[:3]} {gametime}".strip() or gameday,
            "kick": kick,
        }
        mapping[away] = {
            "opp_team": home,
            "opp_label": f"@ {home}",
            "home_away": "@",
            "implied": away_imp,
            "ou": round(total, 1),
            "slate": slate,
            "kickoff": f"{weekday[:3]} {gametime}".strip() or gameday,
            "kick": kick,
        }
    return mapping


def compute_def_funnel_ranks(pstats: pd.DataFrame, max_completed_week: int) -> Dict[str, Dict[str, int]]:
    """
    Rank defenses 1 (easiest / most PPR allowed) to 32 (hardest / fewest PPR allowed)
    per position using completed weeks 1..max_completed_week.
    """
    completed = pstats[
        (pstats["week"] <= max_completed_week)
        & (pstats["position"].isin(["QB", "RB", "WR", "TE"]))
    ].copy()

    opp_col = "opponent_team" if "opponent_team" in completed.columns else "opponent"
    pts_col = "fantasy_points_ppr" if "fantasy_points_ppr" in completed.columns else "fantasy_points"

    ranks: Dict[str, Dict[str, int]] = {}
    for pos in ["QB", "RB", "WR", "TE"]:
        sub = completed[completed["position"] == pos]
        if sub.empty or opp_col not in sub.columns:
            continue
        team_wk = sub.groupby([opp_col, "week"], as_index=False)[pts_col].sum()
        avg_allowed = team_wk.groupby(opp_col)[pts_col].mean().sort_values(ascending=False)
        for idx, team in enumerate(avg_allowed.index, start=1):
            t = str(team).upper()
            ranks.setdefault(t, {"QB": 16, "RB": 16, "WR": 16, "TE": 16})
            ranks[t][pos] = idx
    return ranks


def make_raw_line(
    py: float = 0.0, ptd: float = 0.0, pc: float = 0.0, pi: float = 0.0, p40: float = 0.0,
    ry: float = 0.0, rtd: float = 0.0, ra: float = 0.0, r40: float = 0.0,
    re: float = 0.0, rcy: float = 0.0, rct: float = 0.0, c40: float = 0.0,
    fm: float = 0.08,
) -> Dict[str, float]:
    """Build complete 17-key raw projection object matching index.html's mkRaw/scoreRawLine."""
    return {
        "py": round(max(0.0, py), 1),
        "ptd": round(max(0.0, ptd), 2),
        "pc": round(max(0.0, pc), 1),
        "pfd": round(max(0.0, py) / 21.0, 1),
        "pi": round(max(0.0, pi), 2),
        "p40": round(max(0.0, p40), 2),
        "ry": round(max(0.0, ry), 1),
        "rtd": round(max(0.0, rtd), 2),
        "ra": round(max(0.0, ra), 1),
        "rfd": round(max(0.0, ry) / 17.0, 1),
        "r40": round(max(0.0, r40), 2),
        "re": round(max(0.0, re), 1),
        "rcy": round(max(0.0, rcy), 1),
        "rct": round(max(0.0, rct), 2),
        "rcfd": round(max(0.0, re) * 0.56, 1),
        "c40": round(max(0.0, c40), 2),
        "fm": round(max(0.0, fm), 2),
    }


NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def name_parts(name: str) -> List[str]:
    """Lowercase name words, letters/digits only, without a trailing Jr./Sr./II/III/IV/V."""
    parts = ["".join(ch for ch in w if ch.isalnum()) for w in str(name).lower().split()]
    parts = [w for w in parts if w]
    while len(parts) > 2 and parts[-1] in NAME_SUFFIXES:
        parts.pop()
    return parts


def match_sleeper_player(directory: List[Dict[str, Any]], gsis_id: str, name: str, pos: str, team: str) -> Dict[str, Any]:
    """Find a player's Sleeper record, or {} when there is no single safe match.

    Order: official GSIS id, then name ignoring Jr./Sr./III, then last name + team + position
    (covers nicknames such as Bam / Zonovan Knight).
    """
    team = "LAR" if team == "LA" else team
    if gsis_id:
        for m in directory:
            if m["gsis_id"] == gsis_id:
                return m
    parts = name_parts(name)
    if not parts:
        return {}
    key = "".join(parts)
    named = [m for m in directory if m["key"] == key]
    # Prefer the same position; a player listed at another position still counts if name and team agree
    hits = [m for m in named if m["pos"] == pos] or [m for m in named if m["team"] == team]
    if len(hits) > 1:
        hits = [m for m in hits if m["team"] == team] or hits
    if len(hits) == 1:
        return hits[0]
    if hits:
        return {}
    hits = [m for m in directory if m["last"] == parts[-1] and m["pos"] == pos and m["team"] == team]
    # Require the same first initial or a different player could be picked up; nicknames only pass if nobody else fits
    same_initial = [m for m in hits if m["key"][:1] == key[:1]]
    if len(same_initial) == 1:
        return same_initial[0]
    return hits[0] if len(hits) == 1 else {}


def build_sleeper_min_cache() -> List[Dict[str, Any]]:
    """Fetch Sleeper active NFL player directory (ids, injury/roster status, depth chart) for match_sleeper_player."""
    directory: List[Dict[str, Any]] = []
    try:
        resp = requests.get("https://api.sleeper.app/v1/players/nfl", timeout=35)
        resp.raise_for_status()
        raw = resp.json()
        compact: Dict[str, Dict[str, Any]] = {}
        for sid, p in raw.items():
            pos = p.get("position")
            is_fullback = pos == "FB"
            if is_fullback:
                pos = "RB"  # nflverse and Sleeper fantasy leagues both treat fullbacks as RBs
            if pos not in ("QB", "RB", "WR", "TE"):
                continue
            if not p.get("active") and not p.get("team"):
                continue
            full_name = p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
            inj_st = str(p.get("injury_status") or "").strip().upper()
            ros_st = str(p.get("status") or "").strip().upper()
            dco = p.get("depth_chart_order")
            try:
                dco = int(dco) if dco is not None else None
            except Exception:
                dco = None
            if is_fullback:
                dco = None  # fullback depth order isn't comparable to the RB depth chart
            compact[sid] = {
                "n": full_name,
                "p": pos,
                "t": p.get("team") or "FA",
                "s": inj_st,
                "rs": ros_st,
                "dc": dco,
                "a": p.get("age"),
            }
            # Sleeper's own links to other sites, when it has them (used by build_player_ids.py)
            for short, field in (("g", "gsis_id"), ("e", "espn_id")):
                link = str(p.get(field) or "").strip()
                if link:
                    compact[sid][short] = link
            parts = name_parts(full_name)
            if parts:
                directory.append(
                    {
                        "sleeper_id": sid,
                        "gsis_id": str(p.get("gsis_id") or "").strip(),
                        "key": "".join(parts),
                        "last": parts[-1],
                        "pos": pos,
                        "injury_status": inj_st,
                        "roster_status": ros_st,
                        "depth_chart_order": dco,
                        "team": str(p.get("team") or "").upper(),
                    }
                )
        with open(DATA_DIR / "sleeper_players_min.json", "w", encoding="utf-8") as f:
            json.dump(
                {"updated_utc": dt.datetime.utcnow().isoformat() + "Z", "players": compact},
                f,
                separators=(",", ":"),
            )
        print(f"Cached {len(compact)} active Sleeper skill players (with IR & depth chart order).")
    except Exception as exc:
        print(f"Warning: Sleeper cache refresh skipped ({exc})")
    return directory


def normalize_sb_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    if u.lower().endswith("/rest/v1"):
        u = u[: -len("/rest/v1")]
    return u.rstrip("/")


def supabase_headers(sb_key: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    headers = {
        "apikey": sb_key,
        "Content-Type": "application/json",
        "User-Agent": "GridironOS-Pipeline/6.1",
    }
    # New sb_secret_... keys are NOT JWTs and must ONLY be sent on the apikey header.
    if not sb_key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {sb_key}"
    if extra:
        headers.update(extra)
    return headers


def push_locked_predictions_to_supabase(season: int, week: int, players: List[Dict[str, Any]], snapshot_tag: str) -> None:
    """Optional: Lock immutable pre-kickoff predictions into Supabase (ZERO PII)."""
    sb_url = normalize_sb_url(os.getenv("SUPABASE_URL", ""))
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not sb_url or not sb_key:
        print("Supabase secrets not configured — skipping cloud lock (JSON still generated).")
        return

    # Each manual lock gets its own time, so a second one in the same week is saved too
    if snapshot_tag.startswith("manual"):
        snapshot_tag += dt.datetime.now(dt.timezone.utc).strftime("_%m%d_%H%M%S")

    rows = []
    for p in players:
        rows.append(
            {
                "season": season,
                "week": week,
                "snapshot_tag": snapshot_tag,
                "engine_version": breakout_engine.ENGINE,
                "player_id": p["id"],
                "player_name": p["name"],
                "pos": p["pos"],
                "team": p["team"],
                "opp": p.get("opp_team", p["opp"]),
                "v31_score": p["bo"]["odds"],  # the database column keeps its first name; it holds the breakout odds, 0-100
                "tier": p["bo"]["tier"],
                "proj_raw_json": {**p["raw"], "bo": p["bo"], "year": p.get("year"), **({"model": {k: v for k, v in p["model"].items() if k != "q"}} if "model" in p else {})},
                "triggers": [],
            }
        )

    headers = supabase_headers(sb_key, {"Prefer": "resolution=ignore-duplicates"})
    # Without on_conflict, one repeated row makes Supabase reject the whole batch
    endpoint = f"{sb_url}/rest/v1/locked_predictions?on_conflict=season,week,snapshot_tag,player_id"
    failed = 0
    for i in range(0, len(rows), 100):
        chunk = rows[i : i + 100]
        r = requests.post(endpoint, headers=headers, json=chunk, timeout=20)
        if r.status_code not in (200, 201, 204):
            failed += len(chunk)
            print(f"::warning::Supabase lock failed for {len(chunk)} players ({r.status_code}): {r.text[:200]}")
    print(f"Locked {len(rows) - failed} of {len(rows)} blind predictions to Supabase ({snapshot_tag}).")


def write_accuracy(season: int, info: Dict[str, Any], tiers: List[Dict[str, Any]], year: Dict[str, Any]) -> None:
    """Report card shown in the app: every week of the season as the engine would have called it, plus every live graded week."""
    live: List[Dict[str, Any]] = []
    grades = DATA_DIR / "weekly_grades.json"
    if grades.exists():
        with open(grades, "r", encoding="utf-8") as f:
            hist = json.load(f)
        if int(hist.get("season", 0)) == season:
            live = [w["report"] for w in hist.get("weeks", []) if (w.get("report") or {}).get("engine") == breakout_engine.ENGINE]
    proj = {r["week"]: r for r in info.get("backtest", [])}
    with open(DATA_DIR / "accuracy.json", "w", encoding="utf-8") as f:
        json.dump(
            {
                "engine": breakout_engine.ENGINE,
                "season": season,
                "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "learned_from": breakout_engine.load_model()["learned_from"],
                "trained_games": breakout_engine.load_model()["games"],
                "live": live,
                "backtest": [{**proj.get(r["week"], {}), **r} for r in tiers],
                "year": year,
            },
            f,
            separators=(",", ":"),
        )


def breakout_year(season: int, week: int, table: pd.DataFrame, src: Dict[str, pd.DataFrame]) -> Dict[str, Any]:
    """Updates data/breakout_year.json. If the expert ranks can't be read, last week's file stays."""
    path = breakout_engine.YEAR_PATH
    try:
        year = breakout_engine.build_year(season, week, table, src)
    except Exception as exc:
        print(f"::warning::Breakout Year badges were not updated: {exc}")
        year = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return year if year.get("season") == season else {"season": season, "week": week, "players": []}
    path.write_text(json.dumps(year, separators=(",", ":")), encoding="utf-8")
    return year


def preseason_year() -> None:
    """July to opening night: the draft rooms' Breakout Year list for the season about to start."""
    now = dt.datetime.now(dt.timezone.utc)
    if now.month not in (7, 8, 9):
        return
    season = now.year
    opener = pd.to_datetime(nfl.load_schedules(seasons=[season]).to_pandas()["gameday"]).min()
    if pd.isna(opener) or now.date() > opener.date():
        return
    src = breakout_engine.load(list(range(season - breakout_engine.MEMORY_SEASONS, season)), roster_season=season)
    breakout_year(season, 1, breakout_engine.features(breakout_engine.games_table(src, season, 1), src), src)


def ping_supabase_keepalive() -> None:
    sb_url = normalize_sb_url(os.getenv("SUPABASE_URL", ""))
    sb_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not sb_url or not sb_key:
        return
    headers = supabase_headers(sb_key)
    requests.post(
        f"{sb_url}/rest/v1/keepalive_pings",
        headers=headers,
        json={"source": "github_actions_weekly_radar"},
        timeout=15,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GridironOS full-league weekly_radar.json")
    parser.add_argument("--season", type=int, default=None, help="NFL season year (default: current)")
    parser.add_argument("--week", type=int, default=None, help="Target upcoming NFL week (default: current)")
    parser.add_argument("--lock-snapshot", action="store_true", help="Lock immutable pre-kickoff predictions to Supabase")
    parser.add_argument("--snapshot-tag", type=str, default="pre_kickoff", help="Label for locked snapshot")
    parser.add_argument("--cache-only", action="store_true", help="Only refresh Sleeper player cache + Supabase keepalive")
    args = parser.parse_args()

    if args.cache_only:
        build_sleeper_min_cache()
        ping_supabase_keepalive()
        preseason_year()
        return

    season = args.season or int(nfl.get_current_season())
    target_week = args.week or int(nfl.get_current_week())
    max_completed_week = max(1, target_week - 1)
    print(f"Building GridironOS Radar for Season {season}, Target Week {target_week} (data through Wk {max_completed_week})...")

    sleeper_directory = build_sleeper_min_cache()

    pstats_all = nfl.load_player_stats(seasons=[season], summary_level="week").to_pandas()
    schedules = nfl.load_schedules(seasons=[season]).to_pandas()
    try:
        snaps = nfl.load_snap_counts(seasons=[season]).to_pandas()
    except Exception:
        snaps = pd.DataFrame()
    try:
        injuries = nfl.load_injuries(seasons=[season]).to_pandas()
    except Exception:
        injuries = pd.DataFrame()

    # Keep regular-season completed weeks strictly <= max_completed_week (blind test integrity)
    pstats = pstats_all[
        (pstats_all["week"] <= max_completed_week)
        & (pstats_all["position"].isin(["QB", "RB", "WR", "TE"]))
    ].copy()

    if pstats.empty:
        raise RuntimeError(f"No completed player stats found for season {season} through week {max_completed_week}.")

    team_col = "team" if "team" in pstats.columns else "recent_team"
    pts_col = "fantasy_points_ppr" if "fantasy_points_ppr" in pstats.columns else "fantasy_points"
    name_col = "player_display_name" if "player_display_name" in pstats.columns else "player_name"

    vegas_map = compute_team_vegas_and_opponents(schedules, target_week)

    # Read-only lookup of completed target_week Thu/Fri actuals (never fed into the model)
    thufri_actuals: Dict[str, float] = {}
    wk_actual_rows = pstats_all[
        (pstats_all["week"] == target_week)
        & (pstats_all["position"].isin(["QB", "RB", "WR", "TE"]))
    ]
    if not wk_actual_rows.empty:
        for _, arow in wk_actual_rows.iterrows():
            ateam = str(arow.get(team_col, "") or "").upper()
            if vegas_map.get(ateam, {}).get("slate") == "thufri":
                apid = str(arow.get("player_id", "") or "")
                if apid:
                    thufri_actuals[apid] = round(safe_float(arow.get(pts_col), 0.0), 1)
    def_ranks = compute_def_funnel_ranks(pstats, max_completed_week)

    # Merge snap counts by player name + team + week
    if not snaps.empty and "offense_pct" in snaps.columns:
        snaps_clean = snaps[["player", "team", "week", "offense_snaps", "offense_pct"]].copy()
        snaps_clean["norm_name"] = snaps_clean["player"].astype(str).str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
        snaps_clean = snaps_clean.groupby(["norm_name", "team", "week"], as_index=False).agg(
            {"offense_snaps": "max", "offense_pct": "max"}
        )
        pstats["norm_name"] = pstats[name_col].astype(str).str.lower().str.replace(r"[^a-z0-9]", "", regex=True)
        pstats = pstats.merge(
            snaps_clean,
            left_on=["norm_name", team_col, "week"],
            right_on=["norm_name", "team", "week"],
            how="left",
            suffixes=("", "_snap"),
        )
    else:
        pstats["offense_snaps"] = 0.0
        pstats["offense_pct"] = 0.0

    # Identify currently OUT players so we don't flag injured-out players as breakouts
    out_ids = set()
    tags: Dict[str, str] = {}  # Questionable and Doubtful players stay on the radar with a caution mark
    if not injuries.empty:
        wk_inj = injuries[injuries["week"] == target_week]
        if wk_inj.empty:
            wk_inj = injuries[injuries["week"] == injuries["week"].max()]
        st_col = "report_status" if "report_status" in wk_inj.columns else "status"
        id_col = "gsis_id" if "gsis_id" in wk_inj.columns else "player_id"
        out_ids = set(
            wk_inj[wk_inj[st_col].isin(["Out", "OUT", "IR", "Injured Reserve", "PUP", "Suspended"])][id_col]
            .dropna()
            .astype(str)
        )
        if int(wk_inj["week"].max()) == target_week:
            tags = {str(i): str(t).upper() for i, t in zip(wk_inj[id_col], wk_inj[st_col]) if t in ("Questionable", "Doubtful")}

    radar_players: List[Dict[str, Any]] = []
    late_outs: List[Dict[str, Any]] = []  # ruled out on Sleeper, often after the official injury report
    gone = set(out_ids)  # everyone who can't play this week, so the engine knows whose work is open

    for pid, grp in pstats.groupby("player_id"):
        grp = grp.sort_values("week")
        last = grp.iloc[-1]
        pos = str(last["position"])
        team = str(last[team_col]).upper()
        name = str(last[name_col])
        if team not in vegas_map:
            continue
        if str(pid) in out_ids:
            continue

        # Live Sleeper IR / Out / PUP / Practice Squad / Depth-Chart Starter Gate
        s_meta = match_sleeper_player(sleeper_directory, str(pid), name, pos, team)
        s_inj = s_meta.get("injury_status", "")
        s_ros = s_meta.get("roster_status", "")
        s_dc = s_meta.get("depth_chart_order")
        if s_inj == "OUT":
            late_outs.append({"gsis_id": str(pid), "team": team, "season": season, "week": target_week, "report_status": "Out"})
        if s_inj in {"IR", "OUT", "PUP", "NFI", "SUS", "SUSPENDED", "COV", "NA"}:
            gone.add(str(pid))
            continue
        if s_ros in {"INJURED RESERVE", "INACTIVE", "PRACTICE SQUAD", "NON FOOTBALL INJURY", "PHYSICALLY UNABLE TO PERFORM", "RESERVE/SUSPENDED"}:
            gone.add(str(pid))
            continue

        # Position starter / depth-chart guardrails
        if pos == "QB":
            # Exclude 2nd/3rd/4th-string QBs on Sleeper depth chart
            if s_dc is not None and s_dc >= 2:
                continue
        elif pos in ("RB", "TE"):
            if s_dc is not None and s_dc >= 4:
                continue
        elif pos == "WR":
            if s_dc is not None and s_dc >= 5:
                continue

        # Season-wide activity floor (includes players returning from 3+ week IR/injury absences)
        season_touches = safe_float(grp["carries"].sum()) + safe_float(grp["targets"].sum()) + safe_float(grp["attempts"].sum())
        season_snaps = safe_float(grp["offense_snaps"].sum())
        if pos == "QB" and safe_float(grp["attempts"].sum()) < 15:
            continue
        if pos in ("RB", "WR", "TE") and season_touches < 4 and season_snaps < 25:
            continue

        vg = vegas_map[team]
        opp_team = vg["opp_team"]
        opp_label = vg["opp_label"]
        def_rk = def_ranks.get(opp_team, {}).get(pos, 16)
        implied = vg["implied"]

        l1 = grp.iloc[-1]
        l3 = grp.tail(3)

        s_ppg = round(safe_float(grp[pts_col].mean()), 1)

        # WOPR (0-1) for the season, and targets per route in his last game. Routes are estimated as 56% of his snaps
        if pos == "QB":
            wopr_s = tprr_l1 = 0.0
        else:
            wopr_s = round(float(np.clip(safe_float(grp["wopr"].mean()), 0.0, 1.2)), 2)
            routes = max(8.0, safe_float(l1["offense_snaps"]) * 0.56)
            tprr_l1 = round(float(np.clip((safe_float(l1["targets"]) / routes) * 100.0, 5.0, 45.0)), 1)

        car_pg = safe_float(grp["carries"].mean())
        tgt_pg = safe_float(grp["targets"].mean())
        air_pg = safe_float(grp["receiving_air_yards"].mean()) if "receiving_air_yards" in grp.columns else tgt_pg * 9.0
        r_ypg = round(safe_float(grp["rushing_yards"].mean()), 1)
        w15_pa = safe_int(l1["attempts"])

        # Unified s_xfp across all 4 positions so FPOE = s_ppg - s_xfp is always clean
        if pos == "QB":
            s_xfp = round(13.0 + 0.16 * r_ypg + 0.11 * max(0.0, safe_float(grp["attempts"].mean()) - 25.0), 1)
        elif pos == "RB":
            s_xfp = round(0.72 * car_pg + 1.55 * tgt_pg, 1)
        else:
            s_xfp = round(1.58 * tgt_pg + 0.032 * air_pg + 0.55 * car_pg, 1)

        adot = safe_float(grp["receiving_air_yards"].sum()) / max(1.0, safe_float(grp["targets"].sum())) if "receiving_air_yards" in grp.columns else 9.0

        # Project 17-key raw stat baseline for client-side 2,000-trial Monte Carlo
        matchup_scale = 1.0 + (16.5 - def_rk) * 0.008 + (implied - 22.0) * 0.012
        if pos == "QB":
            raw = make_raw_line(
                py=max(140.0, safe_float(l3["passing_yards"].mean()) * matchup_scale),
                ptd=max(0.6, safe_float(grp["passing_tds"].mean()) * matchup_scale),
                pc=max(12.0, safe_float(l3["completions"].mean()) * matchup_scale),
                pi=max(0.25, safe_float(grp["passing_interceptions"].mean()) if "passing_interceptions" in grp.columns else 0.65),
                p40=0.45,
                ry=max(0.0, safe_float(l3["rushing_yards"].mean())),
                rtd=max(0.05, safe_float(grp["rushing_tds"].mean())),
                ra=max(0.5, safe_float(l3["carries"].mean())),
                r40=0.14 if r_ypg >= 25.0 else 0.03,
                fm=0.12,
            )
        elif pos == "RB":
            raw = make_raw_line(
                ra=max(2.0, safe_float(l3["carries"].mean())),
                ry=max(8.0, safe_float(l3["rushing_yards"].mean()) * matchup_scale),
                rtd=max(0.08, (safe_float(grp["rushing_tds"].mean()) + 0.10) * matchup_scale),
                r40=0.20,
                re=max(0.4, safe_float(l3["receptions"].mean())),
                rcy=max(3.0, safe_float(l3["receiving_yards"].mean())),
                rct=max(0.03, safe_float(grp["receiving_tds"].mean()) + 0.03),
                c40=0.10,
                fm=0.08,
            )
        else:
            raw = make_raw_line(
                re=max(1.2, safe_float(l3["receptions"].mean()) * matchup_scale),
                rcy=max(14.0, safe_float(l3["receiving_yards"].mean()) * matchup_scale),
                rct=max(0.10, (safe_float(grp["receiving_tds"].mean()) + 0.08) * matchup_scale),
                ra=safe_float(l3["carries"].mean()),
                ry=safe_float(l3["rushing_yards"].mean()),
                rtd=safe_float(grp["rushing_tds"].mean()),
                c40=float(np.clip(adot / 42.0, 0.10, 0.42)),
                fm=0.06,
            )

        record: Dict[str, Any] = {
            "id": str(pid),
            "sleeper_id": s_meta.get("sleeper_id", ""),
            "name": name,
            "pos": pos,
            "team": team,
            "opp": opp_label,
            "opp_team": opp_team,
            "game": f"{opp_label} ({vg['kickoff']})",
            "kick": vg["kick"],
            "slate": vg["slate"],
            "loc": "FA",
            "defRk": def_rk,
            "implied": implied,
            "wopr": wopr_s,
            "tprr_15": tprr_l1,
            "games": int(len(grp)),
            "s_ppg": s_ppg,
            "s_xfp": s_xfp,
            "r_ypg": r_ypg,
            "w15_pa": w15_pa,
            "raw": raw,
            "injury_status": s_inj or tags.get(str(pid), ""),
        }

        if vg["slate"] == "thufri" and str(pid) in thufri_actuals:
            record["actualThuFri"] = thufri_actuals[str(pid)]
        radar_players.append(record)

    if not radar_players:
        print(f"No games found for week {target_week}. Keeping the existing radar file.")
        return

    # Learned projections and 90% ranges
    model_info: Dict[str, Any] = {}
    try:
        import projection_model
        import tune_model
        model_info = projection_model.run_for_radar(radar_players, season, target_week, tune_model.load_state()["recipe"], late_outs)
        print(f"Projection model trained on {model_info['trained_games']} player-games.")
    except Exception as exc:
        # The site falls back to plain recent averages; the workflow log shows what went wrong
        print(f"::warning::Projection model failed, using recent averages only: {exc}")
        for p in radar_players:
            p.pop("model", None)

    # Breakout calls. Without them there is no radar, so a failure here stops the run and the last good files stay
    src = breakout_engine.load(list(range(season - breakout_engine.MEMORY_SEASONS, season + 1)))
    upcoming = pd.DataFrame([{"pid": p["id"], "name": p["name"], "position": p["pos"], "team": p["team"]} for p in radar_players])
    table = breakout_engine.features(breakout_engine.games_table(src, season, target_week, upcoming), src, gone, (season, target_week))
    calls = breakout_engine.predict_weekly(breakout_engine.pools(table), breakout_engine.load_model())
    year = breakout_year(season, target_week, table, src)
    badges = {p["id"]: p for p in year["players"]}
    now = calls[~calls["played"]].set_index("pid")
    lights = model_info.get("lights", {})
    pct = lambda v: None if pd.isna(v) else int(100 * float(v))  # rounded down, so 55% always means 55 or more
    for p in radar_players:
        c, b = now.loc[p["id"]], badges.get(p["id"])
        p["bo"] = {"tier": c["tier"], "odds": pct(c["p"]) or 0, "useful": pct(c["p_useful"]) if c["main"] else None, "surge": pct(c["p_surge"]),
                   "open": c["opened"] or None, "avg": None if pd.isna(c["avg"]) else round(float(c["avg"]), 1), "light": p.get("model", {}).pop("light", None) if c["tier"] else None}
        p.get("model", {}).pop("light", None)
        if b:
            p["year"] = {k: b[k] for k in ("on", "pre", "odds", "why", "grad")}
    rank = {"SMASH": 0, "FLAG": 1, "SURGE": 2, "FLEX": 3, "": 4}
    radar_players.sort(key=lambda x: (rank[x["bo"]["tier"]], -x["bo"]["odds"]))
    done = calls[calls["played"] & (calls["season"] == season)]
    tiers = breakout_engine.report(done, lights)
    write_accuracy(season, model_info, tiers, breakout_engine.year_report(year, table))
    counts = {t: sum(p["bo"]["tier"] == t for p in radar_players) for t in rank if t}

    payload = {
        "schema_version": "gridironos_v7",
        "engine_version": breakout_engine.ENGINE,
        "startsit_slope": model_info.get("startsit_slope"),
        "season": season,
        "week": target_week,
        "data_through_week": max_completed_week,
        "updated_utc": dt.datetime.utcnow().isoformat() + "Z",
        "total_screened": len(radar_players),
        "tiers": counts,
        "breakout_year": sum(p["on"] for p in year["players"]),
        "players": radar_players,
    }

    out_path = DATA_DIR / "weekly_radar.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))

    print(f"Wrote {out_path}: {len(radar_players)} players, " + ", ".join(f"{n} {t}" for t, n in counts.items()) + f", {payload['breakout_year']} Breakout Year.")

    try:
        import build_player_ids
        build_player_ids.build(season)
    except Exception as exc:
        # The last good ID file stays in place
        print(f"::warning::Player ID files were not updated: {exc}")
    try:
        import build_dynasty_values
        build_dynasty_values.build(season)
    except Exception as exc:
        print(f"::warning::Dynasty values were not updated: {exc}")
    try:
        import build_player_trends
        build_player_trends.build(season, target_week)
    except Exception as exc:
        print(f"::warning::Player trends were not updated: {exc}")

    if args.lock_snapshot:
        push_locked_predictions_to_supabase(season, target_week, radar_players, args.snapshot_tag)

    ping_supabase_keepalive()


if __name__ == "__main__":
    main()
