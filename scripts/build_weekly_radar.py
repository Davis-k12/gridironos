#!/usr/bin/env python3
"""
GridironOS V6.1 — Automated Full-League Breakout Radar Pipeline
Pulls live NFL data for all 32 teams via nflreadpy (~300-450 active QB/RB/WR/TE),
computes V3.1 Breakout Radar inputs (WOPR, TPRR, xFP/FPOE, Snap Deltas,
70/30 Role Takeover, Cross-Position Slot Vacancy, Vegas Implied Totals, Def Funnels),
and writes:
  - data/weekly_radar.json        (100% schema-aligned with index.html V6.1)
  - data/sleeper_players_min.json (lightweight active player ID map)
Optionally locks immutable pre-kickoff snapshots into Supabase (Zero PII).
"""

import argparse
import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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


def compute_injury_vacancies(
    injuries: pd.DataFrame,
    season_agg: pd.DataFrame,
    target_week: int,
) -> Dict[str, Dict[str, Any]]:
    """
    Calculate same-position AND cross-position (slot/seam) vacated boosts per team.
    - OUT / IR: 100% weight
    - DOUBTFUL: 85% weight
    - QUESTIONABLE: 45% weight
    """
    vac_map: Dict[str, Dict[str, Any]] = {}
    if injuries is None or injuries.empty:
        return vac_map

    wk_inj = injuries[injuries["week"] == target_week].copy()
    if wk_inj.empty:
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
            team_entry["RB"] = min(14.0, round(team_entry["RB"] + boost, 1))
            team_entry["notes"].append(f"{pname} ({st})")
        elif pos == "WR" and u.get("s_tp", 0.0) >= 14.0:
            boost = min(11.0, round(u["s_tp"] * 0.45 * w, 1))
            team_entry["WR"] = min(11.5, round(team_entry["WR"] + boost, 1))
            team_entry["CROSS_SLOT"] = min(8.0, round(team_entry["CROSS_SLOT"] + round(boost * 0.55, 1), 1))
            team_entry["notes"].append(f"{pname} ({st})")
        elif pos == "TE" and u.get("s_tp", 0.0) >= 13.0:
            boost = min(9.0, round(u["s_tp"] * 0.45 * w, 1))
            team_entry["TE"] = min(9.5, round(team_entry["TE"] + boost, 1))
            team_entry["CROSS_SLOT"] = min(8.0, round(team_entry["CROSS_SLOT"] + round(boost * 0.85, 1), 1))
            team_entry["notes"].append(f"TE {pname} ({st})")

    return vac_map


def compute_base_and_v31(rec: Dict[str, Any]) -> Dict[str, Any]:
    """
    Computes:
      - mod: raw matchup modifier (before Slot CB Immunity)
      - baseV30: clean V3.0 base score (before Rules 1-6, vac, cross_vac, mod)
      - v31Score & triggers: exact 1-to-1 mirror of index.html's computeV31(p)
    """
    pos = rec["pos"]
    fm = (16.5 - rec["defRk"]) * 0.55
    vm = float(np.clip((rec["implied"] - 22.0) * 0.55, -4.0, 4.8))
    mod = round(fm + vm + rec["align"], 1)

    # Clean V3.0 base (no double-counting with index.html Rules 1-6)
    if pos == "QB":
        fpoe = rec["s_ppg"] - rec["s_xfp"]
        fpoe_credit = min(5.0, max(0.0, -fpoe)) * min(1.0, safe_float(rec.get("games", 3), 3.0) / 3.0)
        rush_spike = max(0.0, (rec["w15_ry"] - rec["r_ypg"]) / 8.0) + max(0.0, (rec["w15_ra"] - 3.0) * 1.2)
        base_v30 = (
            38.0
            + 0.34 * rec["r_ypg"]
            + 1.55 * rush_spike
            + 0.32 * max(0.0, rec["w15_pa"] - 24.0)
            + 2.3 * fpoe_credit
            + 0.9 * max(0.0, 18.0 - rec["w15_ppr"]) * (1.0 if rec["w15_pa"] >= 30 else 0.3)
        )
    elif pos == "RB":
        s_fpoe = rec["s_ppg"] - rec["s_xfp"]
        w15_fpoe = rec["w15_ppr"] - (0.72 * rec["w15_c"] + 1.55 * rec["w15_t"])
        delta = max(0.0, rec["w15_snap"] - rec["p3_snap"])
        fpoe_scale = min(1.0, safe_float(rec.get("games", 3), 3.0) / 3.0)
        lag = 2.6 * min(5.0, max(0.0, -s_fpoe)) * fpoe_scale + 1.35 * min(6.0, max(0.0, -w15_fpoe))
        base_v30 = (
            22.0
            + 0.25 * rec["w15_snap"]
            + 0.45 * min(delta, 30.0)
            + 0.95 * rec["s_xfp"]
            + 1.45 * rec["w15_t"]
            + lag
        )
    else:
        s_fpoe = rec["s_ppg"] - rec["s_xfp"]
        mult = 1.85 if pos == "WR" else 1.65
        w15_fpoe = rec["w15_ppr"] - rec["w15_t"] * mult
        eff_tp = 0.65 * max(rec["s_tp"], rec["p3_tp"]) + 0.35 * rec["w15_tp"]
        delta = max(0.0, rec["w15_tp"] - rec["p3_tp"])
        base_v30 = (
            (17.0 if pos == "WR" else 18.0)
            + (30.0 if pos == "WR" else 28.0) * rec["wopr"]
            + 0.38 * eff_tp
            + 0.55 * delta
            + 0.90 * max(rec["w15_t"], eff_tp * 0.32)
            + 3.0 * min(5.0, max(0.0, -s_fpoe)) * min(1.0, safe_float(rec.get("games", 3), 3.0) / 3.0)
            + 1.10 * min(6.0, max(0.0, -w15_fpoe))
        )

    base_v30 = round(max(20.0, base_v30), 1)

    # Apply Rules 1-6 identically to index.html computeV31(p)
    tags: List[str] = []
    eff_mod = mod
    if pos == "WR" and rec["slot"] and mod < 0:
        eff_mod = mod * 0.5
        tags.append("Slot CB Immunity")

    raw_score = base_v30 + rec["vac"] + eff_mod

    # Rule 1: Bounce-Back Guard
    if rec["tprr_s"] >= 22.0 and rec["s_ppg"] > 0 and rec["w15_ppr"] < rec["s_ppg"] * 0.5 and eff_mod >= 6.0:
        raw_score += 8.5
        tags.append("Bounce-Back Guard +8.5")

    # Rule 2: TPRR Surge (up to +12.0)
    tprr_delta = rec["tprr_15"] - rec["tprr_s"]
    if rec["tprr_15"] >= 26.0 or tprr_delta >= 5.0:
        tprr_boost = min(12.0, round(max(0.0, rec["tprr_15"] - 24.0) * 1.15 + max(0.0, tprr_delta) * 0.45, 1))
        if tprr_boost > 0:
            raw_score += tprr_boost
            tags.append(f"TPRR {rec['tprr_15']}% +{tprr_boost}")

    # Rule 3: Late-Season Role Takeover (70/30 Override)
    if rec["s_tp"] > 0 and rec["l2_tp"] >= 16.0 and (rec["l2_tp"] / rec["s_tp"]) >= 1.55:
        rt_boost = round(min(9.5, (rec["l2_wopr"] - rec["wopr"]) * 22.0 + 3.0), 1)
        raw_score += max(4.5, rt_boost)
        tags.append("Role Takeover 70/30")

    # Rule 4: Cross-Position Slot/Seam Vacancy
    if rec["cross_vac"] > 0:
        raw_score += rec["cross_vac"]
        tags.append(f"Cross-Pos Vac +{rec['cross_vac']}")

    # Rule 5: WR Designed Rushing + Multi-Week Consecutive Momentum
    if pos == "WR" and rec["l3_car"] >= 2:
        rush_bonus = round(min(5.0, rec["l3_car"] * 2.2), 1)
        raw_score += rush_bonus
        tags.append(f"WR Rush +{rush_bonus}")
    if rec["consec_rising"] >= 2:
        raw_score += 4.5
        tags.append("Momentum +4.5")

    # Rule 6a & 6b: Elite Rush Floor (QB) & Alpha WOPR Floor
    if pos == "QB" and rec["r_ypg"] >= 28.0 and rec["s_ppg"] >= 21.0:
        raw_score += 7.5
        tags.append("Elite Rush Floor +7.5")
    if rec["wopr"] >= 0.72:
        raw_score += 6.0
        tags.append("Alpha WOPR +6.0")

    capped = max(25.0, raw_score) if raw_score <= 88.0 else 88.0 + 10.5 * math.tanh((raw_score - 88.0) / 14.0)
    final_score = min(99.0, round(capped, 1))

    return {
        "baseV30": base_v30,
        "mod": mod,
        "v31Score": final_score,
        "triggers": tags,
    }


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
                "engine_version": "V3.1",
                "player_id": p["id"],
                "player_name": p["name"],
                "pos": p["pos"],
                "team": p["team"],
                "opp": p.get("opp_team", p["opp"]),
                "v31_score": p["v31Score"],
                "tier": p["tier"],
                "proj_raw_json": {**p["raw"], **({"model": {k: v for k, v in p["model"].items() if k != "q"}} if "model" in p else {})},
                "triggers": p["triggers"],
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


def write_accuracy(season: int, info: Dict[str, Any]) -> None:
    """Report card shown in the app: blind backtest for the season plus every live graded week."""
    path = DATA_DIR / "accuracy.json"
    live: List[Dict[str, Any]] = []
    grades = DATA_DIR / "weekly_grades.json"
    if grades.exists():
        with open(grades, "r", encoding="utf-8") as f:
            hist = json.load(f)
        if int(hist.get("season", 0)) == season:
            live = [w["report"] for w in hist.get("weeks", []) if w.get("report")]
    # Flag results in the blind test come from the original V3.1 formula, rebuilt week by week
    old = DATA_DIR / "v31_backtest.json"
    if old.exists():
        with open(old, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if int(saved.get("season", 0)) == season:
            by_week = {int(w["week"]): w for w in saved.get("weeks", [])}
            for row in info["backtest"]:
                row.update(by_week.get(int(row["week"]), {}))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "season": season,
                "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
                "trained_games": info["trained_games"],
                "live": live,
                "backtest": info["backtest"],
            },
            f,
            separators=(",", ":"),
        )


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

    # Read-only lookup of completed target_week Thu/Fri actuals (never fed into V3.1 model inputs)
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

    # Team weekly targets for true target share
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
                "games": len(grp),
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
        out_ids = set(
            wk_inj[wk_inj[st_col].isin(["Out", "OUT", "IR", "Injured Reserve", "PUP", "Suspended"])][id_col]
            .dropna()
            .astype(str)
        )

    radar_players: List[Dict[str, Any]] = []
    late_outs: List[Dict[str, Any]] = []  # ruled out on Sleeper, often after the official injury report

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
            continue
        if s_ros in {"INJURED RESERVE", "INACTIVE", "PRACTICE SQUAD", "NON FOOTBALL INJURY", "PHYSICALLY UNABLE TO PERFORM", "RESERVE/SUSPENDED"}:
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
        l2 = grp.tail(2)
        p3 = grp.iloc[-4:-1] if len(grp) >= 2 else grp.tail(1)
        l3 = grp.tail(3)

        s_ppg = round(safe_float(grp[pts_col].mean()), 1)
        w15_ppr = round(safe_float(l1[pts_col]), 1)

        # Opportunity & efficiency metrics (0-1 for WOPR, 0-100% for target shares and TPRR)
        if pos == "QB":
            wopr_s = 0.0
            wopr_l2 = 0.0
            s_tp = 0.0
            p3_tp = 0.0
            w15_tp = 0.0
            l2_tp = 0.0
            tprr_s_pct = 0.0
            tprr_15_pct = 0.0
        else:
            wopr_s = round(float(np.clip(safe_float(grp["wopr"].mean()) if "wopr" in grp.columns else safe_float(grp["calc_tgt_share"].mean()) / 40.0, 0.0, 1.2)), 2)
            wopr_l2 = round(float(np.clip(safe_float(l2["wopr"].mean()) if "wopr" in l2.columns else safe_float(l2["calc_tgt_share"].mean()) / 40.0, 0.0, 1.2)), 2)
            s_tp = round(safe_float(grp["calc_tgt_share"].mean()), 1)
            p3_tp = round(safe_float(p3["calc_tgt_share"].mean()), 1)
            w15_tp = round(safe_float(l1["calc_tgt_share"]), 1)
            l2_tp = round(safe_float(l2["calc_tgt_share"].mean()), 1)

            # Estimate routes run (~54-56% of offensive snaps) -> TPRR as percentage (e.g., 24.5)
            est_routes_s = max(12.0, safe_float(grp["offense_snaps"].sum()) * 0.54)
            est_routes_l1 = max(8.0, safe_float(l1["offense_snaps"]) * 0.56)
            tprr_s_pct = round(float(np.clip((safe_float(grp["targets"].sum()) / est_routes_s) * 100.0, 5.0, 42.0)), 1)
            tprr_15_pct = round(float(np.clip((safe_float(l1["targets"]) / est_routes_l1) * 100.0, 5.0, 45.0)), 1)

        car_pg = safe_float(grp["carries"].mean())
        tgt_pg = safe_float(grp["targets"].mean())
        air_pg = safe_float(grp["receiving_air_yards"].mean()) if "receiving_air_yards" in grp.columns else tgt_pg * 9.0
        r_ypg = round(safe_float(grp["rushing_yards"].mean()), 1)
        w15_pa = safe_int(l1["attempts"])
        w15_ra = safe_int(l1["carries"])
        w15_ry = safe_int(l1["rushing_yards"])
        w15_t = safe_int(l1["targets"])

        # Unified s_xfp across all 4 positions so FPOE = s_ppg - s_xfp is always clean
        if pos == "QB":
            s_xfp = round(13.0 + 0.16 * r_ypg + 0.11 * max(0.0, safe_float(grp["attempts"].mean()) - 25.0), 1)
        elif pos == "RB":
            s_xfp = round(0.72 * car_pg + 1.55 * tgt_pg, 1)
        else:
            s_xfp = round(1.58 * tgt_pg + 0.032 * air_pg + 0.55 * car_pg, 1)

        w15_snap = round(safe_float(l1["offense_pct"]) * 100.0, 1)
        p3_snap = round(safe_float(p3["offense_pct"].mean()) * 100.0, 1)
        if pos == "QB":
            w15_snap = w15_snap if w15_snap > 0 else 100.0
            p3_snap = p3_snap if p3_snap > 0 else 100.0
        else:
            if w15_snap <= 0:
                w15_snap = min(95.0, round(safe_float(l1["carries"]) * 3.0 + safe_float(l1["targets"]) * 5.5, 1))
            if p3_snap <= 0:
                p3_snap = w15_snap

        adot = safe_float(grp["receiving_air_yards"].sum()) / max(1.0, safe_float(grp["targets"].sum())) if "receiving_air_yards" in grp.columns else 9.0
        is_slot = bool(pos == "WR" and adot <= 8.5 and tgt_pg >= 3.0)

        # Total carries in last 3 games (matches index.html Rule 5: WR l3_car >= 2)
        l3_car = safe_int(l3["carries"].sum())

        # Count consecutive rising opportunity weeks (0, 1, 2, or 3)
        consec_rising = 0
        if len(l3) >= 2:
            if pos in ("WR", "TE"):
                vals = l3["targets"].fillna(0).tolist()
                if len(vals) >= 3 and vals[-1] >= vals[-2] > vals[-3] and vals[-1] >= 5:
                    consec_rising = 2
                elif vals[-1] > vals[-2] and vals[-1] >= 5:
                    consec_rising = 1
            elif pos == "RB":
                vals = (l3["carries"].fillna(0) + l3["targets"].fillna(0)).tolist()
                if len(vals) >= 3 and vals[-1] >= vals[-2] > vals[-3] and vals[-1] >= 12:
                    consec_rising = 2
                elif vals[-1] > vals[-2] and vals[-1] >= 12:
                    consec_rising = 1

        team_vac = vac_map.get(team, {"RB": 0.0, "WR": 0.0, "TE": 0.0, "CROSS_SLOT": 0.0, "notes": []})
        vac_val = float(team_vac.get(pos, 0.0)) if pos in ("RB", "WR", "TE") else 0.0
        cross_vac_val = float(team_vac.get("CROSS_SLOT", 0.0)) if (pos == "WR" and is_slot) else 0.0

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
            vac_mult = 1.0 + min(0.35, vac_val / 40.0)
            raw = make_raw_line(
                ra=max(2.0, safe_float(l3["carries"].mean()) * vac_mult),
                ry=max(8.0, safe_float(l3["rushing_yards"].mean()) * vac_mult * matchup_scale),
                rtd=max(0.08, (safe_float(grp["rushing_tds"].mean()) + 0.10) * vac_mult * matchup_scale),
                r40=0.20,
                re=max(0.4, safe_float(l3["receptions"].mean()) * vac_mult),
                rcy=max(3.0, safe_float(l3["receiving_yards"].mean()) * vac_mult),
                rct=max(0.03, safe_float(grp["receiving_tds"].mean()) + 0.03),
                c40=0.10,
                fm=0.08,
            )
        else:
            vac_mult = 1.0 + min(0.28, (vac_val + cross_vac_val) / 38.0)
            raw = make_raw_line(
                re=max(1.2, safe_float(l3["receptions"].mean()) * vac_mult * matchup_scale),
                rcy=max(14.0, safe_float(l3["receiving_yards"].mean()) * vac_mult * matchup_scale),
                rct=max(0.10, (safe_float(grp["receiving_tds"].mean()) + 0.08) * vac_mult * matchup_scale),
                ra=safe_float(l3["carries"].mean()),
                ry=safe_float(l3["rushing_yards"].mean()),
                rtd=safe_float(grp["rushing_tds"].mean()),
                c40=float(np.clip(adot / 42.0, 0.10, 0.42)),
                fm=0.06,
            )

        tier = "Stud" if s_ppg >= (20.5 if pos == "QB" else 17.5 if pos in ("RB", "WR") else 13.5) else (
            "Starter" if s_ppg >= (16.5 if pos == "QB" else 12.5 if pos in ("RB", "WR") else 9.5) else "Sleeper"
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
            "tier": tier,
            "defRk": def_rk,
            "implied": implied,
            "align": 2.0 if def_rk <= 8 else (1.0 if def_rk <= 14 else 0.0),
            "slot": is_slot,
            "vac": round(vac_val, 1),
            "cross_vac": round(cross_vac_val, 1),
            "wopr": wopr_s,
            "l2_wopr": wopr_l2,
            "s_tp": s_tp,
            "p3_tp": p3_tp,
            "w15_tp": w15_tp,
            "l2_tp": l2_tp,
            "tprr_s": tprr_s_pct,
            "tprr_15": tprr_15_pct,
            "games": int(len(grp)),
            "s_ppg": s_ppg,
            "s_xfp": s_xfp,
            "w15_ppr": w15_ppr,
            "w15_t": w15_t,
            "l3_car": l3_car,
            "consec_rising": consec_rising,
            "r_ypg": r_ypg,
            "w15_ra": w15_ra,
            "w15_ry": w15_ry,
            "w15_pa": w15_pa,
            "p3_snap": p3_snap,
            "w15_snap": w15_snap,
            "w15_c": w15_ra,
            "raw": raw,
            "note": f"Thru Wk {max_completed_week} | {opp_label} (#{def_rk} {pos} Def, {implied} Imp)"
            + (f" | Inj: {', '.join(team_vac['notes'][:2])}" if team_vac.get("notes") else ""),
        }

        scored = compute_base_and_v31(record)
        record.update(scored)
        if vg["slate"] == "thufri" and str(pid) in thufri_actuals:
            record["actualThuFri"] = thufri_actuals[str(pid)]
        radar_players.append(record)

    radar_players.sort(key=lambda x: x["v31Score"], reverse=True)

    if not radar_players:
        print(f"No games found for week {target_week}. Keeping the existing radar file.")
        return

    # Learned projections, 90% ranges and breakout odds. V3.1 stays in the file so both can be graded side by side.
    model_info: Dict[str, Any] = {}
    try:
        import projection_model
        import tune_model
        model_info = projection_model.run_for_radar(radar_players, season, target_week, tune_model.load_state()["recipe"], late_outs)
        radar_players.sort(key=lambda x: x["v31Score"], reverse=True)
        write_accuracy(season, model_info)
        print(f"Model trained on {model_info['trained_games']} player-games.")
    except Exception as exc:
        # The site keeps working on V3.1 numbers; the workflow log shows what went wrong
        print(f"::warning::Projection model failed, using V3.1 numbers only: {exc}")
        for p in radar_players:
            p.pop("model", None)

    payload = {
        "schema_version": "gridironos_v6.1",
        "engine_version": "Breakout Radar V4" if model_info else "Breakout Radar V3.1",
        "startsit_slope": model_info.get("startsit_slope"),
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
