#!/usr/bin/env python3
"""
GridironOS V6.1 — Automated Full-League Breakout Radar Pipeline
Pulls live NFL data for all 32 teams via nflreadpy (~350-450 active QB/RB/WR/TE),
computes V3.1 Breakout Radar inputs (WOPR, TPRR, xFP/FPOE, Snap Deltas,
70/30 Role Takeover, Cross-Position Slot Vacancy, Vegas Implied Totals, Def Funnels),
and writes:
  - data/weekly_radar.json   (consumed automatically by index.html)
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
    """Extract Week N opponent, game day/slate, and Vegas implied team totals."""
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
        home_imp = round(np.clip((total + spread) / 2.0, 12.0, 36.0), 2)
        away_imp = round(np.clip((total - spread) / 2.0, 12.0, 36.0), 2)

        weekday = str(g.get("weekday", "") or "")
        gameday = str(g.get("gameday", "") or "")
        gametime = str(g.get("gametime", "") or "")
        slate = "Thu/Fri" if weekday in ("Thursday", "Friday") else "Sat-Mon"

        mapping[home] = {
            "opp": away,
            "home_away": "vs",
            "implied": home_imp,
            "ou": round(total, 1),
            "slate": slate,
            "kickoff": f"{weekday[:3]} {gametime}".strip() or gameday,
        }
        mapping[away] = {
            "opp": home,
            "home_away": "@",
            "implied": away_imp,
            "ou": round(total, 1),
            "slate": slate,
            "kickoff": f"{weekday[:3]} {gametime}".strip() or gameday,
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


def compute_injury_vacancies(
    injuries: pd.DataFrame,
    season_agg: pd.DataFrame,
    target_week: int,
) -> Dict[str, Dict[str, float]]:
    """
    Calculate same-position AND cross-position (slot/seam) vacated boosts per team.
    - OUT / IR: 100% weight
    - DOUBTFUL: 85% weight
    - QUESTIONABLE: 45% weight
    """
    vac_map: Dict[str, Dict[str, float]] = {}
    if injuries is None or injuries.empty:
        return vac_map

    wk_inj = injuries[injuries["week"] == target_week].copy()
    if wk_inj.empty:
        # Fall back to latest available week in injury dataset
        latest_wk = int(injuries["week"].max())
        wk_inj = injuries[injuries["week"] == latest_wk].copy()

    status_col = "report_status" if "report_status" in wk_inj.columns else "status"
    id_col = "gsis_id" if "gsis_id" in wk_inj.columns else "player_id"

    status_weights = {
        "Out": 1.0,
        "OUT": 1.0,
        "Doubtful": 0.85,
        "DOUBTFUL": 0.85,
        "Questionable": 0.45,
        "QUESTIONABLE": 0.45,
    }

    usage_lookup = season_agg.set_index("player_id").to_dict(orient="index")

    for _, row in wk_inj.iterrows():
        st = str(row.get(status_col, "") or "").strip()
        w = status_weights.get(st, 0.0)
        if w <= 0:
            continue

        pid = str(row.get(id_col, "") or "")
        team = str(row.get("team", "") or "").upper()
        pos = str(row.get("position", "") or "").upper()
        if not team or pos not in ("RB", "WR", "TE"):
            continue

        u = usage_lookup.get(pid)
        if not u:
            continue

        team_entry = vac_map.setdefault(
            team,
            {"RB": 0.0, "WR": 0.0, "TE": 0.0, "CROSS_SLOT": 0.0, "notes": []},
        )
        pname = u.get("player_name", pid)

        if pos == "RB" and u.get("s_xfp_g", 0.0) >= 8.0:
            boost = min(14.0, round(u["s_xfp_g"] * 0.85 * w, 1))
            team_entry["RB"] = min(14.0, team_entry["RB"] + boost)
            team_entry["notes"].append(f"{pname} ({st})")
        elif pos == "WR" and u.get("s_tp", 0.0) >= 14.0:
            boost = min(11.0, round(u["s_tp"] * 0.45 * w, 1))
            team_entry["WR"] = min(11.5, team_entry["WR"] + boost)
            team_entry["CROSS_SLOT"] = min(8.0, team_entry["CROSS_SLOT"] + round(boost * 0.55, 1))
            team_entry["notes"].append(f"{pname} ({st})")
        elif pos == "TE" and u.get("s_tp", 0.0) >= 13.0:
            boost = min(9.0, round(u["s_tp"] * 0.45 * w, 1))
            team_entry["TE"] = min(9.5, team_entry["TE"] + boost)
            # Patch 5B: TE injury opens middle-of-field / slot targets for WRs
            team_entry["CROSS_SLOT"] = min(8.0, team_entry["CROSS_SLOT"] + round(boost * 0.85, 1))
            team_entry["notes"].append(f"TE {pname} ({st})")

    return vac_map


def soft_cap(raw: float) -> float:
    if raw <= 88.0:
        return round(max(25.0, raw), 1)
    return round(88.0 + 10.5 * math.tanh((raw - 88.0) / 14.0), 1)


def compute_v31_score(rec: Dict[str, Any]) -> Dict[str, Any]:
    """Mirror of the hard-baked GridironOS V3.1 Breakout Radar scoring formula."""
    pos = rec["pos"]
    fm = (16.5 - rec["defRk"]) * 0.55
    if pos == "WR" and rec.get("slot") and fm < 0:
        fm *= 0.50
    vm = float(np.clip((rec["imp"] - 22.0) * 0.55, -4.0, 4.8))
    m_mod = round(fm + vm + rec.get("align", 0.0), 1)
    vac_total = round(rec.get("vac", 0.0) + rec.get("crossVac", 0.0), 1)
    tags: List[str] = []

    if pos == "QB":
        exp_qb = 13.0 + 0.16 * rec["rYpg"] + 0.11 * max(0.0, rec["w15Pa"] - 25.0)
        fpoe = rec["sPpg"] - exp_qb
        rush_spike = max(0.0, (rec["w15Ry"] - rec["rYpg"]) / 8.0) + max(0.0, (rec["w15Ra"] - 3.0) * 1.2)
        ceil_floor = 7.5 if (rec["rYpg"] >= 28.0 and rec["sPpg"] >= 21.0) else 0.0
        if ceil_floor > 0:
            tags.append("Elite Rush Floor")
        base = (
            38.0
            + 0.34 * rec["rYpg"]
            + 1.55 * rush_spike
            + 0.32 * max(0.0, rec["w15Pa"] - 24.0)
            + 2.3 * max(0.0, -fpoe)
            + 0.9 * max(0.0, 18.0 - rec["w15Ppg"]) * (1.0 if rec["w15Pa"] >= 30 else 0.3)
            + ceil_floor
        )
    elif pos == "RB":
        s_fpoe = rec["sPpg"] - rec["sXfpG"]
        w15_fpoe = rec["w15Ppr"] - (0.72 * rec["w15C"] + 1.55 * rec["w15T"])
        delta = max(0.0, rec["w15Snap"] - rec["p3Snap"])
        lag = 2.6 * max(0.0, -s_fpoe) + 1.35 * max(0.0, -w15_fpoe)
        base = 22.0 + 0.25 * rec["w15Snap"] + 0.45 * min(delta, 30.0) + 0.95 * rec["sXfpG"] + 1.45 * rec["w15T"] + lag
        if vac_total >= 8.0:
            tags.append(f"Vacated +{vac_total:.1f}")
    else:
        s_fpoe = rec["sPpg"] - rec["sXfp"]
        mult = 1.85 if pos == "WR" else 1.65
        w15_fpoe = rec["w15Ppr"] - rec["w15T"] * mult

        role_takeover = (rec["l2Tp"] >= rec["sTp"] * 1.55 and rec["l2Tp"] >= 16.0) or rec.get("l4Takeover", False)
        if role_takeover:
            eff_wopr = 0.70 * rec["l2Wopr"] + 0.30 * rec["wopr"]
            eff_tp = 0.70 * rec["l2Tp"] + 0.30 * rec["sTp"]
            delta = max(0.0, rec["l2Tp"] - rec["sTp"])
            tags.append("Role Takeover 70/30")
        else:
            eff_wopr = rec["wopr"]
            eff_tp = 0.65 * max(rec["sTp"], rec["p3Tp"]) + 0.35 * rec["w15Tp"]
            delta = max(0.0, rec["w15Tp"] - rec["p3Tp"])

        bounce = 0.0
        if rec["tprrS"] >= 0.22 and rec["w15Ppr"] < 0.50 * rec["sPpg"] and m_mod >= 6.0:
            bounce = 8.5
            tags.append("Bounce-Back Guard")

        tprr_delta = max(0.0, rec["tprr15"] - rec["tprrS"])
        tprr_bonus = 0.0
        if rec["tprr15"] >= 0.26 or tprr_delta >= 0.05:
            tprr_bonus = min(12.0, max(0.0, (rec["tprr15"] - 0.22) * 80.0) + tprr_delta * 55.0)
            if tprr_bonus >= 3.5:
                tags.append(f"TPRR {rec['tprr15'] * 100:.1f}%")

        gadget = min(5.0, rec.get("l3Car", 0.0) * 2.2) if pos == "WR" else 0.0
        if gadget >= 2.0:
            tags.append(f"WR Rush +{gadget:.1f}")

        momentum = 4.5 if rec.get("consecRising") else 0.0
        if momentum > 0:
            tags.append("Multi-Wk Ramp")

        if rec.get("crossVac", 0.0) > 0:
            tags.append(f"Cross-Pos Vac +{rec['crossVac']:.1f}")
        elif rec.get("vac", 0.0) >= 6.0:
            tags.append(f"Vacated +{rec['vac']:.1f}")

        alpha_floor = 6.0 if eff_wopr >= 0.72 else 0.0
        base = (
            (17.0 if pos == "WR" else 18.0)
            + (30.0 if pos == "WR" else 28.0) * eff_wopr
            + 0.38 * eff_tp
            + 0.55 * delta
            + 0.90 * max(rec["w15T"], eff_tp * 0.32)
            + 3.0 * max(0.0, -s_fpoe)
            + 1.10 * max(0.0, -w15_fpoe)
            + bounce
            + tprr_bonus
            + gadget
            + momentum
            + alpha_floor
        )

    score = soft_cap(base + vac_total + m_mod)
    return {"v31Score": score, "baseScore": round(base, 1), "matchupMod": m_mod, "triggers": tags}


def build_sleeper_min_cache() -> Dict[str, str]:
    """Fetch Sleeper active NFL player directory once per day and build name->sleeper_id map."""
    name_to_sleeper: Dict[str, str] = {}
    try:
        resp = requests.get("https://api.sleeper.app/v1/players/nfl", timeout=35)
        resp.raise_for_status()
        raw = resp.json()
        compact: Dict[str, Dict[str, Any]] = {}
        for sid, p in raw.items():
            pos = p.get("position")
            if pos not in ("QB", "RB", "WR", "TE"):
                continue
            if not p.get("active") and not p.get("team"):
                continue
            full_name = p.get("full_name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
            compact[sid] = {
                "n": full_name,
                "p": pos,
                "t": p.get("team") or "FA",
                "s": p.get("injury_status") or "",
                "a": p.get("age"),
            }
            norm = "".join(ch for ch in full_name.lower() if ch.isalnum())
            if norm:
                name_to_sleeper[norm] = sid
        with open(DATA_DIR / "sleeper_players_min.json", "w", encoding="utf-8") as f:
            json.dump(
                {"updated_utc": dt.datetime.utcnow().isoformat() + "Z", "players": compact},
                f,
                separators=(",", ":"),
            )
        print(f"Cached {len(compact)} active Sleeper skill players.")
    except Exception as exc:
        print(f"Warning: Sleeper cache refresh skipped ({exc})")
    return name_to_sleeper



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

    rows = []
    for p in players:
        rows.append(
            {
                "season": season,
                "week": week,
                "snapshot_tag": snapshot_tag,
                "engine_version": "V3.1",
                "player_id": p["id"],
                "player_name": p["name"],
                "pos": p["pos"],
                "team": p["team"],
                "opp": p["opp"],
                "v31_score": p["v31Score"],
                "tier": p["tier"],
                "proj_raw_json": p["raw"],
                "triggers": p["triggers"],
            }
        )

    headers = supabase_headers(sb_key, {"Prefer": "resolution=ignore-duplicates"})
    endpoint = f"{sb_url}/rest/v1/locked_predictions"
    for i in range(0, len(rows), 100):
        chunk = rows[i : i + 100]
        r = requests.post(endpoint, headers=headers, json=chunk, timeout=20)
        if r.status_code not in (200, 201, 204):
            print(f"Supabase lock warning ({r.status_code}): {r.text[:200]}")
    print(f"Locked {len(rows)} blind predictions to Supabase ({snapshot_tag}).")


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
        return

    season = args.season or int(nfl.get_current_season())
    target_week = args.week or int(nfl.get_current_week())
    max_completed_week = max(1, target_week - 1)
    print(f"Building GridironOS V3.1 Radar for Season {season}, Target Week {target_week} (data through Wk {max_completed_week})...")

    name_to_sleeper = build_sleeper_min_cache()

    pstats = nfl.load_player_stats(seasons=[season], summary_level="week").to_pandas()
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
    pstats = pstats[
        (pstats["week"] <= max_completed_week)
        & (pstats["position"].isin(["QB", "RB", "WR", "TE"]))
    ].copy()

    if pstats.empty:
        raise RuntimeError(f"No completed player stats found for season {season} through week {max_completed_week}.")

    team_col = "team" if "team" in pstats.columns else "recent_team"
    pts_col = "fantasy_points_ppr" if "fantasy_points_ppr" in pstats.columns else "fantasy_points"
    name_col = "player_display_name" if "player_display_name" in pstats.columns else "player_name"

    vegas_map = compute_team_vegas_and_opponents(schedules, target_week)
    def_ranks = compute_def_funnel_ranks(pstats, max_completed_week)

    # Team weekly pass attempts & targets for true target share
    team_wk_tgts = pstats.groupby([team_col, "week"], as_index=False)["targets"].sum().rename(columns={"targets": "team_targets"})
    pstats = pstats.merge(team_wk_tgts, on=[team_col, "week"], how="left")
    pstats["calc_tgt_share"] = np.where(
        pstats["team_targets"] > 0,
        (pstats["targets"].fillna(0) / pstats["team_targets"]) * 100.0,
        0.0,
    )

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

    # Build per-player aggregates for injury vacancy lookup first
    season_summary_rows = []
    for pid, grp in pstats.groupby("player_id"):
        grp = grp.sort_values("week")
        last_row = grp.iloc[-1]
        pos = str(last_row["position"])
        team = str(last_row[team_col]).upper()
        games = len(grp)
        car_pg = safe_float(grp["carries"].mean())
        tgt_pg = safe_float(grp["targets"].mean())
        season_summary_rows.append(
            {
                "player_id": str(pid),
                "player_name": str(last_row[name_col]),
                "pos": pos,
                "team": team,
                "s_tp": safe_float(grp["calc_tgt_share"].mean()),
                "s_xfp_g": round(0.72 * car_pg + 1.55 * tgt_pg, 2),
                "games": games,
            }
        )
    season_agg_df = pd.DataFrame(season_summary_rows)
    vac_map = compute_injury_vacancies(injuries, season_agg_df, target_week)

    # Identify currently OUT players so we don't flag injured-out players as breakouts
    out_ids = set()
    if not injuries.empty:
        wk_inj = injuries[injuries["week"] == target_week]
        if wk_inj.empty:
            wk_inj = injuries[injuries["week"] == injuries["week"].max()]
        st_col = "report_status" if "report_status" in wk_inj.columns else "status"
        id_col = "gsis_id" if "gsis_id" in wk_inj.columns else "player_id"
        out_ids = set(wk_inj[wk_inj[st_col].isin(["Out", "OUT"])][id_col].dropna().astype(str))

    radar_players: List[Dict[str, Any]] = []

    for pid, grp in pstats.groupby("player_id"):
        grp = grp.sort_values("week")
        last = grp.iloc[-1]
        pos = str(last["position"])
        team = str(last[team_col]).upper()
        name = str(last[name_col])
        if team not in vegas_map:
            continue  # Bye week or inactive team
        if str(pid) in out_ids:
            continue  # Ruled OUT for target week

        # Active screening threshold: appeared in recent 3 weeks with meaningful snaps/touches/targets
        recent3 = grp[grp["week"] >= max(1, max_completed_week - 2)]
        if recent3.empty:
            continue
        rec_touches = safe_float(recent3["carries"].sum()) + safe_float(recent3["targets"].sum()) + safe_float(recent3["attempts"].sum())
        rec_snaps = safe_float(recent3["offense_snaps"].sum())
        if pos == "QB" and safe_float(recent3["attempts"].sum()) < 15:
            continue
        if pos in ("RB", "WR", "TE") and rec_touches < 4 and rec_snaps < 25:
            continue

        vg = vegas_map[team]
        opp = vg["opp"]
        def_rk = def_ranks.get(opp, {}).get(pos, 16)
        imp = vg["implied"]

        # Rolling windows strictly <= max_completed_week
        l1 = grp.iloc[-1]
        l2 = grp.tail(2)
        p3 = grp.iloc[-4:-1] if len(grp) >= 2 else grp.tail(1)
        l3 = grp.tail(3)

        s_ppg = round(safe_float(grp[pts_col].mean()), 2)
        w15_ppr = round(safe_float(l1[pts_col]), 2)

        # Opportunity & efficiency metrics
        wopr_s = round(safe_float(grp["wopr"].mean()) if "wopr" in grp.columns else safe_float(grp["calc_tgt_share"].mean()) / 40.0, 3)
        wopr_l2 = round(safe_float(l2["wopr"].mean()) if "wopr" in l2.columns else safe_float(l2["calc_tgt_share"].mean()) / 40.0, 3)
        s_tp = round(safe_float(grp["calc_tgt_share"].mean()), 1)
        p3_tp = round(safe_float(p3["calc_tgt_share"].mean()), 1)
        w15_tp = round(safe_float(l1["calc_tgt_share"]), 1)
        l2_tp = round(safe_float(l2["calc_tgt_share"].mean()), 1)

        # Approximate routes run (~55% of offensive snaps on pass-catching plays) for TPRR
        est_routes_s = max(12.0, safe_float(grp["offense_snaps"].sum()) * 0.54)
        est_routes_l1 = max(8.0, safe_float(l1["offense_snaps"]) * 0.56)
        tprr_s = round(float(np.clip(safe_float(grp["targets"].sum()) / est_routes_s, 0.05, 0.42)), 3)
        tprr_15 = round(float(np.clip(safe_float(l1["targets"]) / est_routes_l1, 0.05, 0.45)), 3)

        # Expected Fantasy Points (xFP) per game
        car_pg = safe_float(grp["carries"].mean())
        tgt_pg = safe_float(grp["targets"].mean())
        air_pg = safe_float(grp["receiving_air_yards"].mean()) if "receiving_air_yards" in grp.columns else tgt_pg * 9.0
        s_xfp_rb = round(0.72 * car_pg + 1.55 * tgt_pg, 2)
        s_xfp_pass = round(1.58 * tgt_pg + 0.032 * air_pg + 0.55 * car_pg, 2)

        w15_snap = round(safe_float(l1["offense_pct"]) * 100.0, 1)
        p3_snap = round(safe_float(p3["offense_pct"].mean()) * 100.0, 1)
        if w15_snap <= 0:
            w15_snap = min(95.0, round(safe_float(l1["carries"]) * 3.0 + safe_float(l1["targets"]) * 5.5, 1))
        if p3_snap <= 0:
            p3_snap = w15_snap

        adot = safe_float(grp["receiving_air_yards"].sum()) / max(1.0, safe_float(grp["targets"].sum())) if "receiving_air_yards" in grp.columns else 9.0
        is_slot = bool(pos == "WR" and adot <= 8.5 and tgt_pg >= 3.0)

        l3_car = round(safe_float(l3["carries"].mean()), 2)
        consec_rising = False
        if len(l3) >= 3:
            t_vals = l3["targets"].fillna(0).tolist()
            consec_rising = (t_vals[2] >= t_vals[1] > t_vals[0]) and t_vals[2] >= 5

        l4_takeover = False
        if len(grp) >= 6:
            early_tp = safe_float(grp.iloc[:-4]["calc_tgt_share"].mean())
            late4_tp = safe_float(grp.tail(4)["calc_tgt_share"].mean())
            l4_takeover = (early_tp > 0 and late4_tp >= early_tp * 1.45 and late4_tp >= 17.0)

        team_vac = vac_map.get(team, {"RB": 0.0, "WR": 0.0, "TE": 0.0, "CROSS_SLOT": 0.0, "notes": []})
        vac_val = float(team_vac.get(pos, 0.0)) if pos in ("RB", "WR", "TE") else 0.0
        cross_vac_val = float(team_vac.get("CROSS_SLOT", 0.0)) if (pos == "WR" and is_slot) else 0.0

        # Project raw stat baseline for the client-side 2,000-trial Monte Carlo simulator
        matchup_scale = 1.0 + (16.5 - def_rk) * 0.008 + (imp - 22.0) * 0.012
        if pos == "QB":
            raw = {
                "pass_yds": round(max(140.0, safe_float(l3["passing_yards"].mean()) * matchup_scale), 1),
                "comp": round(max(12.0, safe_float(l3["completions"].mean()) * matchup_scale), 1),
                "pass_td": round(max(0.6, safe_float(grp["passing_tds"].mean()) * matchup_scale), 2),
                "int": round(max(0.25, safe_float(grp["passing_interceptions"].mean()) if "passing_interceptions" in grp.columns else 0.65), 2),
                "rush_yds": round(max(0.0, safe_float(l3["rushing_yards"].mean())), 1),
                "rush_att": round(max(0.5, safe_float(l3["carries"].mean())), 1),
                "rush_td": round(max(0.05, safe_float(grp["rushing_tds"].mean())), 2),
                "p40": 0.42,
                "p40_td": 0.18,
            }
        elif pos == "RB":
            vac_mult = 1.0 + min(0.35, vac_val / 40.0)
            raw = {
                "rush_att": round(max(2.0, safe_float(l3["carries"].mean()) * vac_mult), 1),
                "rush_yds": round(max(8.0, safe_float(l3["rushing_yards"].mean()) * vac_mult * matchup_scale), 1),
                "rush_td": round(max(0.08, (safe_float(grp["rushing_tds"].mean()) + 0.12) * vac_mult * matchup_scale), 2),
                "rec": round(max(0.4, safe_float(l3["receptions"].mean()) * vac_mult), 1),
                "rec_yds": round(max(3.0, safe_float(l3["receiving_yards"].mean()) * vac_mult), 1),
                "rec_td": round(max(0.03, safe_float(grp["receiving_tds"].mean()) + 0.04), 2),
                "r40": 0.16,
                "c40": 0.10,
            }
        else:
            vac_mult = 1.0 + min(0.28, (vac_val + cross_vac_val) / 38.0)
            raw = {
                "rec": round(max(1.2, safe_float(l3["receptions"].mean()) * vac_mult * matchup_scale), 1),
                "rec_yds": round(max(14.0, safe_float(l3["receiving_yards"].mean()) * vac_mult * matchup_scale), 1),
                "rec_td": round(max(0.10, (safe_float(grp["receiving_tds"].mean()) + 0.10) * vac_mult * matchup_scale), 2),
                "rush_att": round(l3_car, 1),
                "rush_yds": round(safe_float(l3["rushing_yards"].mean()), 1),
                "rush_td": round(safe_float(grp["rushing_tds"].mean()), 2),
                "c40": round(float(np.clip(adot / 45.0, 0.10, 0.38)), 2),
            }

        tier = "Stud" if s_ppg >= (20.5 if pos == "QB" else 17.5 if pos in ("RB", "WR") else 13.5) else (
            "Starter" if s_ppg >= (16.5 if pos == "QB" else 12.5 if pos in ("RB", "WR") else 9.5) else "Sleeper"
        )

        norm_key = "".join(ch for ch in name.lower() if ch.isalnum())
        record: Dict[str, Any] = {
            "id": str(pid),
            "sleeper_id": name_to_sleeper.get(norm_key, ""),
            "name": name,
            "pos": pos,
            "team": team,
            "opp": opp,
            "game": f"{vg['home_away']} {opp} ({vg['kickoff']})",
            "slate": vg["slate"],
            "tier": tier,
            "defRk": def_rk,
            "imp": imp,
            "align": 2.0 if def_rk <= 8 else (1.0 if def_rk <= 14 else 0.0),
            "slot": is_slot,
            "vac": round(vac_val, 1),
            "crossVac": round(cross_vac_val, 1),
            "wopr": wopr_s,
            "l2Wopr": wopr_l2,
            "sTp": s_tp,
            "p3Tp": p3_tp,
            "w15Tp": w15_tp,
            "l2Tp": l2_tp,
            "l4Takeover": l4_takeover,
            "tprrS": tprr_s,
            "tprr15": tprr_15,
            "sPpg": s_ppg,
            "sXfp": s_xfp_pass,
            "w15Ppr": w15_ppr,
            "w15T": safe_int(l1["targets"]),
            "l3Car": l3_car,
            "consecRising": consec_rising,
            "rYpg": round(safe_float(grp["rushing_yards"].mean()), 1),
            "w15Ra": safe_int(l1["carries"]),
            "w15Ry": safe_int(l1["rushing_yards"]),
            "w15Pa": safe_int(l1["attempts"]),
            "w15Ppg": w15_ppr,
            "sXfpG": s_xfp_rb,
            "p3Snap": p3_snap,
            "w15Snap": w15_snap,
            "w15C": safe_int(l1["carries"]),
            "raw": raw,
            "note": f"Thru Wk {max_completed_week} | {vg['home_away']} {opp} (#{def_rk} {pos} Def, {imp} Imp)"
            + (f" | Inj: {', '.join(team_vac['notes'][:2])}" if team_vac.get("notes") else ""),
        }

        scored = compute_v31_score(record)
        record.update(scored)
        radar_players.append(record)

    radar_players.sort(key=lambda x: x["v31Score"], reverse=True)

    payload = {
        "schema_version": "gridironos_v6.1",
        "engine_version": "Breakout Radar V3.1",
        "season": season,
        "week": target_week,
        "data_through_week": max_completed_week,
        "updated_utc": dt.datetime.utcnow().isoformat() + "Z",
        "total_screened": len(radar_players),
        "flagged_count": sum(1 for p in radar_players if p["v31Score"] >= 68.0),
        "smash_count": sum(1 for p in radar_players if p["v31Score"] >= 78.0),
        "players": radar_players,
    }

    out_path = DATA_DIR / "weekly_radar.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))

    print(
        f"Wrote {out_path} — Screened {payload['total_screened']} active NFL players | "
        f"{payload['smash_count']} SMASH (78+) | {payload['flagged_count']} FLAGGED (68+)."
    )

    if args.lock_snapshot:
        push_locked_predictions_to_supabase(season, target_week, radar_players, args.snapshot_tag)

    ping_supabase_keepalive()


if __name__ == "__main__":
    main()
