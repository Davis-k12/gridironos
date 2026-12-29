#!/usr/bin/env python3
"""
GridironOS breakout engine. The only breakout formula in the app.

Part 1, BREAKOUT YEAR: who has his first starter-level season. Preseason odds pick 20 names for the draft rooms and Weeks 1-3.
  From his 4th game on, this season's points, usage and snaps decide. He graduates once a 4-game average reaches the star line.
Part 2, BREAKOUT WEEK: fading memory (a game counts half as much every 6 games) plus what the defense gives up.
  One tier per player: SMASH LOCK, BREAKOUT FLAG, WAIVER SURGE or FLEX START.

Every number uses only games finished before the week being predicted.
Weights are learned once a year from earlier seasons and kept in data/breakout_model.json:
    python scripts/breakout_engine.py --train 2026      learns from 2016-2025
"""

import argparse
import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
MODEL_PATH, YEAR_PATH = DATA_DIR / "breakout_model.json", DATA_DIR / "breakout_year.json"
ENGINE = "breakout-2"

POS = ["QB", "RB", "WR", "TE"]
BOOM = {"QB": 24.0, "RB": 18.0, "WR": 18.0, "TE": 14.0}    # breakout week
USEFUL = {"QB": 18.0, "RB": 12.0, "WR": 12.0, "TE": 9.0}   # useful start
STAR = {"QB": 18.0, "RB": 14.0, "WR": 14.0, "TE": 11.0}    # star average, and the graduation line
QUIET = {"RB": 10.0, "WR": 10.0, "TE": 8.0}                # Waiver Surge: averages less than this
SPIKE = {"RB": 15.0, "WR": 15.0, "TE": 12.0}               # Waiver Surge: a hit
SMASH_AT, FLAG_AT, FLEX_AT, SURGE_AT = 0.55, 0.45, 0.50, 0.30

HALF_LIFE = 6.0
PRIOR = {0: 1.0, 1: 0.75, 2: 0.50, 3: 0.25}                # last season's share after this many games this season
REGRESS, EXIT = 0.25, 0.10                                 # pull toward the mean; share of usual snaps that counts as an early injury exit
LEFT = ["CUT", "TRD", "TRC", "TRT", "RET", "UFA", "RFA", "RSR"]   # roster codes for players no longer with the team
MEMORY_SEASONS = 3                                         # older games are down to about 2% weight
FIX = {"LAR": "LA", "OAK": "LV", "SD": "LAC", "STL": "LA", "JAC": "JAX", "WSH": "WAS", "ARZ": "ARI", "BLT": "BAL", "CLV": "CLE", "HST": "HOU"}

INPUTS = {
    "QB": ["ppr", "xfp", "att", "car", "pyds", "ptd", "td"],
    "RB": ["ppr", "xfp", "snap", "car", "tgt", "rz", "yards", "td"],
    "WR": ["ppr", "xfp", "snap", "target_share", "air_yards_share", "wopr", "ez_tgt", "yards", "td"],
    "TE": ["ppr", "xfp", "snap", "target_share", "air_yards_share", "wopr", "ez_tgt", "yards", "td"],
}
METRICS = sorted({c for v in INPUTS.values() for c in v})
DVP = ["d_ppr", "d_xfp", "d_yards", "d_td"]
GAME = ["implied", "spread", "home"]
LONG = ["ppr", "xfp", "snap", "tgt", "car", "target_share", "yards", "att", "pyds", "ptd", "rz"]
SURGE = ["long_" + c for c in LONG] + ["l1_ppr", "l1_xfp", "l1_snap", "rise", "snap_rise", "eff", "games", "high", "pick", "yrs",
                                       "vac", "vac_any", "line", "ahead", "own_part", "new_vac", "d_ppr", "d_xfp", "implied", "spread", "home"]


# ---------------------------------------------------------------- memory

def fade(vals: np.ndarray, group: np.ndarray, season: np.ndarray, base: np.ndarray, use: np.ndarray, blend: bool = True) -> np.ndarray:
    """What was known before each row: earlier games, each counting half as much every HALF_LIFE games, across seasons.
    blend = lean on last season's average (pulled 25% to the position mean) for the first 4 games of a season.
    Rows must be in time order inside each group. `use` is False for early injury exits, which count nowhere."""
    n, m = vals.shape
    ok = ~np.isnan(vals) & use[:, None]
    V = np.where(ok, vals, 0.0)
    out = np.full((n, m), np.nan)
    q = 0.5 ** (1 / HALF_LIFE)
    start = np.flatnonzero(np.r_[True, group[1:] != group[:-1]])
    for a, b in zip(start, np.r_[start[1:], n]):
        S, N, tot, cnt = np.zeros(m), np.zeros(m), np.zeros(m), np.zeros(m)
        year, last, games = None, None, 0
        for i in range(a, b):
            if season[i] != year:
                if year is not None and cnt.any():
                    last = (year, np.where(cnt > 0, tot / np.where(cnt > 0, cnt, 1), np.nan))
                year, tot, cnt, games = season[i], np.zeros(m), np.zeros(m), 0
            cur = np.where(N > 0, S / np.where(N > 0, N, 1), np.nan)
            w = PRIOR.get(games, 0.0) if blend else 0.0
            if w and last is not None and last[0] == year - 1:
                p = (1 - REGRESS) * last[1] + REGRESS * base[i]
                cur = np.where(np.isnan(p), cur, np.where(np.isnan(cur), p, w * p + (1 - w) * cur))
            out[i] = cur
            if use[i]:
                S = q * S + V[i]; N = q * N + ok[i]
                tot += V[i]; cnt += ok[i]; games += 1
    return out


def season_window(vals: np.ndarray, group: np.ndarray, season: np.ndarray, base: np.ndarray, use: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(this season's average so far with the same early-season blend, the same without it, last-4-games average with it), before each row."""
    n, m = vals.shape
    ok = ~np.isnan(vals) & use[:, None]
    V = np.where(ok, vals, 0.0)
    full, raw, four = (np.full((n, m), np.nan) for _ in range(3))
    start = np.flatnonzero(np.r_[True, group[1:] != group[:-1]])

    def mean(rows):
        k = ok[rows].sum(0)
        return np.where(k > 0, V[rows].sum(0) / np.where(k > 0, k, 1), np.nan)

    def mix(cur, prior, w, c):
        return np.where(np.isnan(prior), cur, np.where(np.isnan(cur), prior if c == 0 else np.nan, w * prior + (1 - w) * cur))

    for a, b in zip(start, np.r_[start[1:], n]):
        cut = np.flatnonzero(np.r_[True, season[a:b][1:] != season[a:b][:-1]]) + a
        last = None
        for s, e in zip(cut, np.r_[cut[1:], b]):
            prior = (1 - REGRESS) * last[1] + REGRESS * base[s] if last is not None and last[0] == season[s] - 1 else None
            g: List[int] = []
            for i in range(s, e):
                c = len(g); w = PRIOR.get(c, 0.0)
                raw[i] = mean(g) if c else np.nan
                l4 = mean(g[-4:]) if c else np.full(m, np.nan)
                if w and prior is not None:
                    full[i], four[i] = mix(raw[i], prior, w, c), mix(l4, prior, w, c)
                else:
                    full[i], four[i] = raw[i], l4
                if use[i]:
                    g.append(i)
            if g:
                last = (season[s], mean(g))
    return full, raw, four


# ---------------------------------------------------------------- data

def _plays(p: pd.DataFrame) -> pd.DataFrame:
    """Red zone and end zone work, and points added per dropback, for every player-game."""
    p = p[(p["season_type"] == "REG") & p["posteam"].notna() & (p["two_point_attempt"] != 1)]
    K = ["season", "week"]
    t = p[p["receiver_player_id"].notna() & (p["sack"] != 1)]
    t = t.assign(pid=t["receiver_player_id"], rz_tgt=t["yardline_100"] <= 20, ez_tgt=t["air_yards"].fillna(0) >= t["yardline_100"])
    r = p[p["rusher_player_id"].notna()]
    r = r.assign(pid=r["rusher_player_id"], rz_car=r["yardline_100"] <= 20)
    q = p[p["passer_player_id"].notna()]
    q = q.assign(pid=q["passer_player_id"], db=1, db_epa=q["epa"])
    a = t.groupby(K + ["pid"])[["rz_tgt", "ez_tgt"]].sum().join(r.groupby(K + ["pid"])[["rz_car"]].sum(), how="outer")
    return a.join(q.groupby(K + ["pid"])[["db", "db_epa"]].sum(), how="outer").fillna(0).astype(float).reset_index()


def load(seasons: List[int], roster_season: Optional[int] = None) -> Dict[str, pd.DataFrame]:
    """Everything the engine reads. roster_season = a season that has rosters and a schedule but no games yet."""
    import nflreadpy as nfl
    ro = ["season", "week", "team", "gsis_id", "position", "status", "full_name"]
    rosters = nfl.load_rosters_weekly(seasons).select(ro).to_pandas()
    if roster_season:
        rosters = pd.concat([rosters, nfl.load_rosters([roster_season]).to_pandas().assign(week=1)[ro]], ignore_index=True)
    cols = ["season", "week", "season_type", "posteam", "yardline_100", "air_yards", "sack", "epa", "two_point_attempt",
            "passer_player_id", "rusher_player_id", "receiver_player_id"]
    return {
        "stats": nfl.load_player_stats(seasons, summary_level="week").to_pandas(),
        "sched": nfl.load_schedules(seasons + ([roster_season] if roster_season else [])).to_pandas(),
        "snaps": nfl.load_snap_counts(seasons).to_pandas(),
        "opp": nfl.load_ff_opportunity(seasons, stat_type="weekly").select(["season", "week", "player_id", "total_fantasy_points_exp"]).to_pandas(),
        "inj": nfl.load_injuries(seasons).to_pandas(),
        "plays": pd.concat([_plays(nfl.load_pbp([y]).select(cols).to_pandas()) for y in seasons], ignore_index=True),
        "rush": nfl.load_pfr_advstats([y for y in seasons if y >= 2018], stat_type="rush", summary_level="week").to_pandas(),
        "players": nfl.load_players().select(["gsis_id", "pfr_id", "draft_pick", "rookie_season"]).to_pandas(),
        "rosters": rosters,
    }


def games_table(src: Dict[str, pd.DataFrame], season: int, week: int, upcoming: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """One row per player-game before `season`/`week`, plus the upcoming rows (pid, name, position, team), which have no result."""
    K = ["season", "week", "pid"]
    st = src["stats"]
    st = st[(st["season_type"] == "REG") & st["position"].isin(POS) & ((st["season"] < season) | ((st["season"] == season) & (st["week"] < week)))]
    f = lambda c: st[c].fillna(0).astype(float)
    d = pd.DataFrame({
        "season": st["season"].astype(int), "week": st["week"].astype(int), "pid": st["player_id"], "name": st["player_display_name"],
        "position": st["position"], "team": st["team"].replace(FIX), "ppr": st["fantasy_points_ppr"].astype(float),
        "yards": f("receiving_yards") + f("rushing_yards"), "td": f("receiving_tds") + f("rushing_tds"), "recyds": f("receiving_yards"), "ryds": f("rushing_yards"),
        "pyds": f("passing_yards"), "ptd": f("passing_tds"), "att": f("attempts"), "car": f("carries"), "tgt": f("targets"),
        "target_share": f("target_share"), "air_yards_share": f("air_yards_share"), "wopr": f("wopr")})
    link = src["players"][["pfr_id", "gsis_id"]].dropna().drop_duplicates("pfr_id").set_index("pfr_id")["gsis_id"]
    s = src["snaps"]
    s = s[s["game_type"] == "REG"].assign(pid=s["pfr_player_id"].map(link)).dropna(subset=["pid"])
    d = d.merge(s.groupby(K, as_index=False)[["offense_pct", "offense_snaps"]].max().rename(columns={"offense_pct": "snap", "offense_snaps": "snaps"}), on=K, how="left")
    o = src["opp"].dropna(subset=["player_id"])
    o = o.assign(season=o["season"].astype(int), week=o["week"].astype(float).astype(int), pid=o["player_id"])
    d = d.merge(o.groupby(K, as_index=False)["total_fantasy_points_exp"].sum().rename(columns={"total_fantasy_points_exp": "xfp"}), on=K, how="left")
    d = d.merge(src["plays"].drop_duplicates(K), on=K, how="left")
    r = src["rush"]
    r = r[r["game_type"] == "REG"].assign(pid=r["pfr_player_id"].map(link)).dropna(subset=["pid"])
    d = d.merge(r.groupby(K, as_index=False)[["rushing_yards_after_contact"]].sum(min_count=1).rename(columns={"rushing_yards_after_contact": "yaco"}), on=K, how="left")
    for c in ("rz_tgt", "ez_tgt", "rz_car", "db", "db_epa"):
        d[c] = d[c].fillna(0.0)
    d["rz"] = d["rz_tgt"] + d["rz_car"]
    d["xfp"] = d["xfp"].fillna(0.0)
    d["played"] = True
    if upcoming is not None and len(upcoming):
        d = pd.concat([d, upcoming.assign(season=season, week=week, played=False, team=upcoming["team"].replace(FIX))], ignore_index=True)

    g = src["sched"]
    g = g[g["game_type"] == "REG"]
    side = lambda a, b, z: pd.DataFrame({"season": g["season"], "week": g["week"], "team": g[a + "_team"].replace(FIX), "opp": g[b + "_team"].replace(FIX),
                                         "home": int(z > 0), "spread": z * g["spread_line"], "implied": (g["total_line"] + z * g["spread_line"]) / 2})
    d = d.merge(pd.concat([side("home", "away", 1), side("away", "home", -1)]), on=["season", "week", "team"], how="inner")
    return d.sort_values(["pid", "season", "week"]).reset_index(drop=True)


def _last_year(d: pd.DataFrame, by: str, cols: List[str], keys: pd.DataFrame) -> np.ndarray:
    m = d.groupby([by, "season"])[cols].mean()
    m.index = [(p, s + 1) for p, s in m.index]
    return m.reindex(list(zip(keys[by], keys["season"]))).to_numpy(float)


def features(d: pd.DataFrame, src: Dict[str, pd.DataFrame], gone: Optional[Set[str]] = None, target: Optional[Tuple[int, int]] = None) -> pd.DataFrame:
    """Adds every model input. `gone` = players known to be out for the target (season, week) beyond the injury report."""
    pid = d.groupby("pid").ngroup().to_numpy(); sea = d["season"].to_numpy()
    done = d["played"].to_numpy(bool)
    usual = d.groupby(["pid", "season"])["snap"].transform(lambda x: x.shift(1).expanding().mean())
    use = ~(d["snap"] < EXIT * usual).fillna(False).to_numpy()
    real = d[done]
    out = pd.DataFrame(fade(d[METRICS].to_numpy(float), pid, sea, _last_year(real, "position", METRICS, d), use), columns=METRICS).add_prefix("f_")

    W = ["ppr", "xfp", "yards", "td", "pyds", "att"]
    base = _last_year(real, "position", W, d)
    full, raw, four = season_window(d[W].to_numpy(float), pid, sea, base, use)
    F, R4 = pd.DataFrame(full, columns=W), pd.DataFrame(four, columns=W)
    out["avg"] = pd.Series(raw[:, 0]).fillna(F["ppr"]); out["avg_raw"] = raw[:, 0]
    out["role"] = np.maximum(F["xfp"].fillna(0), R4["xfp"].fillna(0)); out["passes"] = np.maximum(F["att"].fillna(0), R4["att"].fillna(0))
    out["known"] = F["ppr"].notna()

    # What each defense gave up, minus what those same players usually do
    exp = F[W].fillna(pd.DataFrame(base * 0.5, columns=W)).fillna(0)
    act = d[W].copy()
    q = (d["position"] == "QB").to_numpy()
    act.loc[q, "yards"] += act.loc[q, "pyds"]; exp.loc[q, "yards"] += exp.loc[q, "pyds"]
    z = d[["opp", "position", "season", "week"]].copy()
    for c in ("ppr", "xfp", "yards", "td"):
        z["d_" + c] = np.where(done, act[c] - exp[c], np.nan)
    A = z.groupby(["opp", "position", "season", "week"], as_index=False)[DVP].sum(min_count=1).sort_values(["opp", "position", "season", "week"]).reset_index(drop=True)
    b2 = _last_year(A.dropna(subset=DVP), "position", DVP, A)
    A[DVP] = season_window(A[DVP].to_numpy(float), A.groupby(["opp", "position"]).ngroup().to_numpy(), A["season"].to_numpy(), b2, A["d_ppr"].notna().to_numpy())[0]
    out[DVP] = d[["opp", "position", "season", "week"]].merge(A, on=["opp", "position", "season", "week"], how="left")[DVP].to_numpy()

    # Waiver Surge: a longer memory, the last game, and work left behind by teammates who are out
    L = fade(d[LONG].to_numpy(float), pid, sea, np.full((len(d), len(LONG)), np.nan), use, blend=False)
    for i, c in enumerate(LONG):
        out["long_" + c] = L[:, i]
    gp = d.groupby("pid")
    for c in ("ppr", "xfp", "snap"):
        out["l1_" + c] = gp[c].shift(1)
    out["eff"] = out["long_ppr"] - out["long_xfp"]; out["rise"] = out["l1_xfp"] - out["long_xfp"]; out["snap_rise"] = out["l1_snap"] - out["long_snap"]
    out["games"] = gp.cumcount().clip(upper=48)
    out["high"] = gp["ppr"].transform(lambda x: x.shift(1).rolling(16, min_periods=1).max())
    ppl = src["players"].drop_duplicates("gsis_id").set_index("gsis_id")
    out["pick"] = np.log(d["pid"].map(ppl["draft_pick"]).fillna(260).astype(float))
    out["yrs"] = (d["season"] - d["pid"].map(ppl["rookie_season"])).clip(0, 12).astype(float)
    d = pd.concat([d.drop(columns=[c for c in out if c in d]), out], axis=1)
    return _open_jobs(d, src, gone or set(), target)


def _open_jobs(d: pd.DataFrame, src: Dict[str, pd.DataFrame], gone_now: Set[str], target: Optional[Tuple[int, int]]) -> pd.DataFrame:
    """Everyone who is missing this week at each position, how much work they all leave, and where each player stands in line for it.
    Missing = ruled out, inactive or on injured reserve, however long ago it started; a player hurt since before Week 1 counts with
    last season's usage. Someone who left the team (cut, traded) counts for 8 weeks and is marked as gone."""
    ro = src["rosters"]
    ro = ro[ro["gsis_id"].notna()].assign(team=ro["team"].replace(FIX))
    ro = ro[~ro["status"].isin(LEFT)]
    club = ro.groupby(["season", "week", "team"])["gsis_id"].agg(set).to_dict()
    hurt = ro[(ro["status"] != "ACT") & ro["position"].isin(POS)].drop_duplicates(["season", "team", "gsis_id"]).groupby(["season", "team"])[["week", "gsis_id"]].apply(lambda x: list(zip(x["gsis_id"], x["week"]))).to_dict()
    end = d[d["played"]].groupby(["pid", "season"]).tail(1)
    end = {(p, y): (float(l), pos, n) for p, y, l, pos, n in zip(end["pid"], end["season"], end["long_xfp"].fillna(0), end["position"], end["name"])}
    act = ro[ro["status"] == "ACT"].groupby(["season", "week", "team"])["gsis_id"].agg(set).to_dict()
    i = src["inj"]
    i = i[i["report_status"].isin(["Out", "Doubtful"])][["season", "week", "gsis_id"]].dropna()
    outs = set(zip(i["season"].astype(int), i["week"].astype(int), i["gsis_id"]))
    played = d.groupby(["team", "season", "week"])["pid"].agg(set).to_dict()
    cols = ("vac", "vac_any", "line", "ahead", "own_part", "new_vac")
    res = {c: np.zeros(len(d)) for c in cols}
    opened = np.full(len(d), "", object)
    for (tm, y), g in d.groupby(["team", "season"]):
        hist: Dict[str, Tuple[float, str, int, str]] = {}   # player: (usage, position, last week played, name)
        never = {p: (wk, end[(p, y - 1)]) for p, wk in hurt.get((y, tm), []) if (p, y - 1) in end}
        for w, h in g.sort_values("week").groupby("week"):
            for p in [p for p, (wk, _) in never.items() if wk <= w and p not in hist]:   # last season's usage, for someone who has not played yet
                l, pos, nm = never[p][1]
                hist[p] = (l, pos, 0, nm)
            now = target == (y, w)
            roster = act.get((y, w, tm))
            if roster is None and now:                      # this week's roster is not out yet: use the newest one
                late = [k for k in act if k[0] == y and k[2] == tm and k[1] < w]
                roster = act[max(late)] if late else set(hist)
            # The radar lists people who should play. This week's roster, once it is out, knows better who is inactive
            here = roster if now and (y, w, tm) in act else (roster or set()) | played[(tm, y, w)]
            away = lambda p: (y, w, p) in outs or p not in here or (now and p in gone_now)
            team_now = club.get((y, w, tm))
            if team_now is None:
                late = [k for k in club if k[0] == y and k[2] == tm and k[1] < w]
                team_now = club[max(late)] if late else set(hist)
            gone = {p: v for p, v in hist.items() if away(p)}
            left = {p: v for p, v in hist.items() if p not in gone}
            big = {p: v for p, v in gone.items() if v[0] >= 4 and (p in team_now or w - v[2] <= 8)}
            for k, p, pos, l in zip(h.index, h["pid"], h["position"], h["long_xfp"].fillna(0)):
                m = [(v[0], q) for q, v in big.items() if v[1] == pos and q != p]
                oth = [v[0] for q, v in left.items() if v[1] == pos and q != p]
                vac = sum(v for v, _ in m)
                res["vac"][k] = vac
                res["vac_any"][k] = sum(v[0] for v in big.values() if v[1] != "QB")
                res["line"][k] = 1 + sum(o > l for o in oth)
                res["ahead"][k] = max(oth, default=0)
                res["own_part"][k] = vac * (l + .5) / (l + .5 + sum(oth))
                res["new_vac"][k] = sum(v for v, q in m if big[q][2] >= w - 2)
                if m:
                    opened[k] = ", ".join(hist[q][3] + ("" if q in team_now else " (left team)") for _, q in sorted(m, reverse=True))
            for p, pos, l, x, nm in zip(h["pid"], h["position"], h["long_xfp"].fillna(0), h["xfp"].fillna(0), h["name"]):
                o = hist.get(p) if (hist.get(p) or (0, "", 0))[2] else None
                hist[p] = (.75 * o[0] + .25 * x if o else (.75 * l + .25 * x if l else x), pos, w, nm)
    return d.assign(opened=opened, **res)


# ---------------------------------------------------------------- weekly model

def pools(d: pd.DataFrame) -> pd.DataFrame:
    """Which model a player-game belongs to, and what counts as a hit."""
    pos = d["position"]
    d = d.copy()
    d["main"] = np.where(pos == "QB", d["passes"] >= 12, d["role"] >= 5) & d["known"]
    d["star"] = np.fmax(d["avg"], d["f_ppr"]) >= pos.map(STAR)
    d["quiet"] = (pos != "QB") & (np.fmax(d["avg_raw"].fillna(0), d["long_ppr"].fillna(0)) < pos.map(QUIET)) & (d["snap"].notna() | ~d["played"])
    d["hit"] = d["ppr"] >= pos.map(BOOM)
    d["hit_useful"] = (d["ppr"] >= pos.map(USEFUL)) & (d["ppr"] > d["avg"].fillna(0))
    d["hit_surge"] = d["ppr"] >= pos.map(SPIKE)
    return d


def _fit(X: np.ndarray, y: np.ndarray) -> Dict[str, Any]:
    from sklearn.linear_model import LogisticRegression
    med = np.nan_to_num(np.nanmedian(X, 0))
    Z = np.where(np.isnan(X), med, X)
    mu, sd = Z.mean(0), Z.std(0) + 1e-9
    m = LogisticRegression(C=0.1, max_iter=2000).fit((Z - mu) / sd, y)
    w = m.coef_[0] / sd
    return {"fill": med.tolist(), "w": w.tolist(), "b": float(m.intercept_[0] - (w * mu).sum())}


def _odds(m: Dict[str, Any], X: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(m["b"] + np.where(np.isnan(X), m["fill"], X) @ np.array(m["w"]))))


def _trees(X: np.ndarray, y: np.ndarray, fill: List[float]) -> List[str]:
    import lightgbm as lgb
    Z = np.where(np.isnan(X), fill, X)
    p = dict(objective="binary", num_leaves=8, learning_rate=.04, min_child_samples=80, bagging_fraction=.8, bagging_freq=1, feature_fraction=.7,
             verbose=-1, num_threads=2, deterministic=True, force_row_wise=True)
    return [lgb.train({**p, "seed": s}, lgb.Dataset(Z, y), 150).model_to_string() for s in (1, 2)]


def _tree_odds(texts: List[str], X: np.ndarray, fill: List[float]) -> np.ndarray:
    import lightgbm as lgb
    Z = np.where(np.isnan(X), fill, X)
    return np.mean([lgb.Booster(model_str=t).predict(Z) for t in texts], axis=0)


def main_inputs(pos: str) -> List[str]:
    return ["f_" + c for c in INPUTS[pos]] + DVP + GAME


def fit_weekly(d: pd.DataFrame) -> Dict[str, Any]:
    out: Dict[str, Any] = {"break": {}, "useful": {}, "surge": {}}
    for p in POS:
        a = d[d["main"] & (d["position"] == p)]
        X = a[main_inputs(p)].to_numpy(float)
        out["break"][p] = _fit(X, a["hit"].to_numpy(int))
        n = ~a["star"].to_numpy(bool)
        out["useful"][p] = _fit(X[n], a["hit_useful"].to_numpy(int)[n])
        if p != "QB":
            b = d[d["quiet"] & (d["position"] == p)]
            X = b[SURGE].to_numpy(float); y = b["hit_surge"].to_numpy(int)
            m = _fit(X, y)
            m["trees"] = _trees(X, y, m["fill"])
            out["surge"][p] = m
    return out


def predict_weekly(d: pd.DataFrame, model: Dict[str, Any]) -> pd.DataFrame:
    """Odds and the one tier each player gets."""
    d = d.copy()
    for c in ("p", "p_useful", "p_surge"):
        d[c] = np.nan
    for p in POS:
        i = d.index[(d["position"] == p) & d["known"]]
        if len(i):
            X = d.loc[i, main_inputs(p)].to_numpy(float)
            d.loc[i, "p"], d.loc[i, "p_useful"] = _odds(model["break"][p], X), _odds(model["useful"][p], X)
        i = d.index[(d["position"] == p) & d["quiet"]]
        if p != "QB" and len(i):
            X = d.loc[i, SURGE].to_numpy(float); m = model["surge"][p]
            d.loc[i, "p_surge"] = (_odds(m, X) + _tree_odds(m["trees"], X, m["fill"])) / 2
    p = d["p"].where(d["main"], 0).fillna(0)
    d["tier"] = np.select([p >= SMASH_AT, p >= FLAG_AT, d["quiet"] & (d["p_surge"] >= SURGE_AT), d["main"] & ~d["star"] & (d["p_useful"] >= FLEX_AT)],
                          ["SMASH", "FLAG", "SURGE", "FLEX"], "")
    d["tier_hit"] = np.select([d["tier"].isin(["SMASH", "FLAG"]), d["tier"] == "SURGE", d["tier"] == "FLEX"], [d["hit"], d["hit_surge"], d["hit_useful"]], False).astype(bool)
    return d


def load_model() -> Dict[str, Any]:
    with open(MODEL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def train(season: int, src: Optional[Dict[str, pd.DataFrame]] = None) -> Dict[str, Any]:
    """Learn the weekly weights from 2016 through the season before `season`."""
    src = src or load(list(range(2015, season)))
    d = pools(features(games_table(src, season, 1), src))
    d = d[(d["season"] >= 2016) & (d["season"] < season)]
    import nflreadpy as nfl
    w = nfl.load_player_stats(list(range(2010, season)), summary_level="week").to_pandas()
    w = w[(w["season_type"] == "REG") & w["position"].isin(POS) & (w[["targets", "carries", "attempts"]].fillna(0).sum(axis=1) > 0)]
    y = w.groupby(["player_id", "season"]).agg(pos=("position", "last"), n=("week", "size"), ppg=("fantasy_points_ppr", "mean")).reset_index()
    done = sorted(y[(y["n"] >= 8) & (y["ppg"] >= y["pos"].map(LINE))]["player_id"].unique())   # already had a starter-level season
    model = {"engine": ENGINE, "season": season, "done": done, "learned_from": f"2016-{season - 1}", "games": int(d["main"].sum()), **fit_weekly(d)}
    with open(MODEL_PATH, "w", encoding="utf-8") as f:
        json.dump(model, f, separators=(",", ":"))
    return model


# ---------------------------------------------------------------- breakout year

LINE = {"QB": 17.0, "RB": 13.0, "WR": 13.0, "TE": 10.0}    # a starter-level season: this many points a game over 8+ games
RANK_LINE = {"QB": 12, "RB": 24, "WR": 30, "TE": 12}
UNRANKED = {"QB": 40, "RB": 90, "WR": 120, "TE": 50}
YEAR_AT, YEAR_LIST, YEAR_LAST_WEEK = 0.26, 20, 13          # odds that keep the badge, preseason list size, last week it shows
# Learned on 2020-2025 (tests/test_ranker_conviction_breakout.py on the research branch) and frozen
PRESEASON = {"start": 0.39503, "rank": -2.34211, "last": 1.06645, "eff": 0.06357, "pick": -0.43783, "moved": -0.46758, "rookie": 0.49627}
HANDOFF = [  # (games played up to, start, preseason score, points, expected points, snap share)
    (3, -2.65311, 0.39600, 1.35923, 1.23728, -0.16964),
    (5, -2.74446, 0.38801, 1.49763, 1.33022, -0.09737),
    (8, -3.17360, 0.30993, 2.20811, 1.19689, -0.31725),
    (99, -2.54094, 0.26285, 2.88790, 0.37201, -0.78744),
]
WHY = {"QB": ["ypa", "epa", "rush"], "RB": ["tprr", "yaco", "rzs"], "WR": ["tprr", "yprr", "rzs"], "TE": ["tprr", "yprr", "rzs"]}
WHY_NAMES = {"tprr": "TPRR", "yprr": "YPRR", "yaco": "YAC/carry", "rzs": "Red-zone share", "ypa": "Yards/attempt", "epa": "EPA/dropback", "rush": "Rush yards"}
ROUTES = 0.54   # routes are not public during the season, so they are estimated from snaps, like TPRR elsewhere in the app


def _marks(g: pd.DataFrame, small: bool) -> pd.DataFrame:
    """Efficiency per player over the games in `g`. small = in-season minimums, half the full-season ones."""
    k = 0.5 if small else 1.0
    g = g.assign(trz=g.groupby(["season", "week", "team"])["rz"].transform("sum"), y1=g["yaco"].fillna(0), c1=g["car"].where(g["yaco"].notna(), 0), r1=g["snaps"].fillna(0) * ROUTES)
    s = g.groupby(["pid", "position"])[["tgt", "recyds", "r1", "y1", "c1", "rz", "trz", "pyds", "att", "db_epa", "db", "ryds", "xfp"]].sum()
    n = g.groupby(["pid", "position"]).size()
    rate = lambda a, b, lo: (s[a] / s[b].clip(lower=1)).where(s[b] >= lo * k)
    return pd.DataFrame({"tprr": rate("tgt", "r1", 80), "yprr": rate("recyds", "r1", 80), "yaco": rate("y1", "c1", 40), "rzs": rate("rz", "trz", 10),
                         "ypa": rate("pyds", "att", 100), "epa": rate("db_epa", "db", 100), "rush": s["ryds"] / n, "xpg": s["xfp"] / n}).reset_index("position")


def expert_ranks(before: str) -> Dict[str, int]:
    """Position rank in the last expert consensus published before a date. Read when it runs, never saved."""
    import nflreadpy as nfl
    import polars as pl
    box = os.environ.get("FF_ARCHIVE")   # a local copy of the same two public files, for testing
    e = (pl.read_parquet(Path(box) / "db_fpecr.parquet") if box else nfl.load_ff_rankings("all")).filter((pl.col("ecr_type") == "ro") & pl.col("page_type").is_in(["redraft-overall", "redraft-offense"]) & pl.col("pos").is_in(POS))
    e = e.select(["id", "pos", "ecr", "scrape_date"]).to_pandas()
    e["day"] = e["scrape_date"].astype(str).str[:10]
    e = e[(e["day"] >= before[:4] + "-07-01") & (e["day"] < before)]
    if e.empty:
        return {}
    e = e[e["day"] == e["day"].max()].sort_values("ecr").drop_duplicates("id")
    e["rank"] = e.groupby("pos").cumcount() + 1
    ids = pd.read_csv(Path(box) / "db_playerids.csv", low_memory=False) if box else nfl.load_ff_playerids().to_pandas()
    ids = ids[["fantasypros_id", "gsis_id"]].dropna()
    link = {str(int(float(a))): b for a, b in zip(ids["fantasypros_id"], ids["gsis_id"])}
    return {link[k]: int(r) for k, r in zip(e["id"].astype(float).astype(int).astype(str), e["rank"]) if k in link}


def preseason_scores(season: int, d: pd.DataFrame, src: Dict[str, pd.DataFrame], ranks: Dict[str, int], done: Set[str]) -> pd.DataFrame:
    """Everyone who has never had a starter-level season, with his preseason score. Uses nothing from `season` except who is on a team."""
    ro = src["rosters"]
    ro = ro[(ro["season"] == season) & ro["gsis_id"].notna()]
    ro = ro[ro["week"] == ro["week"].min()]
    r = ro.assign(position=ro["position"].replace("FB", "RB"), team=ro["team"].replace(FIX))
    r = r[r["position"].isin(POS)].drop_duplicates("gsis_id").rename(columns={"gsis_id": "pid", "full_name": "name"})[["pid", "name", "position", "team"]]
    g = d[d["played"] & (d["tgt"] + d["car"] + d["att"] > 0)]
    old = g[g["season"] < season]
    s = old.groupby(["pid", "season"]).agg(pos=("position", "last"), n=("ppr", "size"), ppg=("ppr", "mean")).reset_index()
    done = done | set(s[(s["n"] >= 8) & (s["ppg"] >= s["pos"].map(LINE))]["pid"])
    last = old[old["season"] == season - 1]
    ppg, team = last.groupby("pid")["ppr"].mean(), last.sort_values("week").groupby("pid")["team"].last()
    m = _marks(d[d["played"] & (d["season"] == season - 1)], small=False)
    pct = pd.DataFrame({c: m.groupby("position")[c].rank(pct=True).where([c in WHY[p] for p in m["position"]]) for c in WHY_NAMES}).mean(axis=1)
    ppl = src["players"].drop_duplicates("gsis_id").set_index("gsis_id")
    r["rookie"] = (season - r["pid"].map(ppl["rookie_season"]) <= 0).astype(float)
    r = r[~r["pid"].isin(done) & (r["pid"].isin(ppg.index) | (r["rookie"] == 1))].copy()
    cap = r["position"].map(UNRANKED).astype(float)
    r["order"] = r["pid"].map(ranks).fillna(cap).clip(upper=cap) / r["position"].map(RANK_LINE)
    w = PRESEASON
    r["score"] = (w["start"] + w["rank"] * np.log(r["order"]) + w["last"] * r["pid"].map(ppg).fillna(0) / r["position"].map(LINE)
                  + w["eff"] * r["pid"].map(pct).fillna(0.5) + w["pick"] * np.log(r["pid"].map(ppl["draft_pick"]).fillna(260).astype(float))
                  + w["moved"] * (r["pid"].map(team).notna() & (r["pid"].map(team) != r["team"])) + w["rookie"] * r["rookie"])
    r = r.sort_values(["score", "order"], ascending=[False, True]).reset_index(drop=True)
    r["listed"] = r.index < YEAR_LIST
    return r


def live_score(pre: float, games: int, pts: float, usage: float, snap: float) -> float:
    _, b, a, p, u, s = next(h for h in HANDOFF if games <= h[0])
    return 1 / (1 + float(np.exp(-(b + a * pre + p * pts + u * usage + s * snap))))


def year_status(r: pd.DataFrame, d: pd.DataFrame, season: int, week: int, cuts: Dict[str, Dict[str, float]]) -> Dict[str, Dict[str, Any]]:
    """Walks the season up to kickoff of `week`. {player: on, odds, why, pre (on the preseason list), grad (week he graduated)}."""
    w = d[d["played"] & (d["season"] == season) & (d["week"] < week) & (d["tgt"] + d["car"] + d["att"] > 0)]
    by = {p: g.sort_values("week") for p, g in w.groupby("pid")}
    marks = _marks(d[d["played"] & (d["season"] == season) & (d["week"] < week)], small=True) if len(w) else pd.DataFrame()
    out: Dict[str, Dict[str, Any]] = {}
    for x in r.itertuples():
        g = by.get(x.pid)
        n = 0 if g is None else len(g)
        line, star = LINE[x.position], STAR[x.position]
        weeks, pts, xfp = ([], [], []) if g is None else (g["week"].tolist(), g["ppr"].tolist(), g["xfp"].tolist())
        snap = [] if g is None else g["snap"].fillna(0).tolist()

        def entering(wk: int) -> Tuple[bool, Optional[float]]:
            if wk > YEAR_LAST_WEEK:
                return False, None
            if wk <= 3:
                return bool(x.listed), None
            c = sum(v < wk for v in weeks)
            if c < 3:
                return False, None
            o = live_score(x.score, c, np.mean(pts[:c]) / line, np.mean(xfp[:c]) / line, float(np.mean(snap[:c])))
            return o >= YEAR_AT, o

        crossed = next((weeks[i] for i in range(3, n) if np.mean(pts[i - 3:i + 1]) >= star), None)
        grad = crossed if crossed is not None and any(entering(v)[0] for v in range(1, crossed + 1)) else None
        on, odds = entering(week) if crossed is None else (False, None)
        if not (on or grad or x.listed):
            continue
        why = []
        if on and week > 3 and x.pid in marks.index:
            why = [WHY_NAMES[c] for c in WHY[x.position] if marks.at[x.pid, c] >= cuts[x.position][c]]
        out[x.pid] = {"on": on, "pre": bool(x.listed), "odds": None if odds is None else int(100 * odds), "why": why, "grad": grad}
    return out


def why_cuts(d: pd.DataFrame, season: int) -> Dict[str, Dict[str, float]]:
    """Top 20% at each position over the seasons before this one, among players with a real role."""
    m = pd.concat([_marks(g, small=False) for _, g in d[d["played"] & (d["season"] < season)].groupby("season")])
    m = m[m["xpg"] >= 3]
    return {p: {c: float(m.loc[m["position"] == p, c].quantile(0.8)) for c in WHY[p]} for p in POS}


def build_year(season: int, week: int, d: pd.DataFrame, src: Dict[str, pd.DataFrame], ranks: Optional[Dict[str, int]] = None,
               done: Optional[Set[str]] = None) -> Dict[str, Any]:
    """The Breakout Year file read by the draft rooms and the Radar. Holds no expert rank."""
    g = src["sched"]
    opener = str(g[(g["season"] == season) & (g["game_type"] == "REG")]["gameday"].min())[:10]
    ranks = expert_ranks(opener) if ranks is None else ranks
    if len(ranks) < 150:
        raise RuntimeError(f"Only {len(ranks)} preseason ranks found for {season}")
    r = preseason_scores(season, d, src, ranks, set(load_model()["done"]) if done is None else done)
    st = year_status(r, d, season, week, why_cuts(d, season))
    info = r.set_index("pid")
    return {"engine": ENGINE, "season": season, "week": week, "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "players": [{"id": p, "name": info.at[p, "name"], "pos": info.at[p, "position"], "team": info.at[p, "team"], **v} for p, v in st.items()]}


def year_report(year: Dict[str, Any], d: pd.DataFrame) -> Dict[str, Any]:
    """How the preseason list and the in-season badge have done so far."""
    g = d[d["played"] & (d["season"] == year["season"]) & (d["tgt"] + d["car"] + d["att"] > 0)]
    s = g.groupby("pid").agg(n=("ppr", "size"), ppg=("ppr", "mean"))
    rows = []
    for p in year["players"]:
        n, ppg = (int(s.at[p["id"], "n"]), float(s.at[p["id"], "ppg"])) if p["id"] in s.index else (0, 0.0)
        rows.append({"name": p["name"], "pos": p["pos"], "team": p["team"], "pre": p["pre"], "grad": p["grad"], "games": n, "ppg": round(ppg, 1),
                     "hit": n >= 8 and ppg >= LINE[p["pos"]]})
    pre = [x for x in rows if x["pre"]]
    return {"season": year["season"], "through": int(g["week"].max()) if len(g) else 0, "listed": len(pre), "listed_hits": sum(x["hit"] for x in pre),
            "badged": len(rows), "graduated": sum(x["grad"] is not None for x in rows), "badged_hits": sum(x["hit"] for x in rows), "players": rows}


# ---------------------------------------------------------------- weekly report card

def report(d: pd.DataFrame, lights: Optional[Dict[Tuple[int, str], str]] = None) -> List[Dict[str, Any]]:
    """Hits and calls for each tier, week by week. Lights are graded on every tiered player."""
    out = []
    for wk, g in d.groupby("week"):
        row: Dict[str, Any] = {"week": int(wk), "engine": ENGINE, "players": int(len(g)), "booms": int(g["hit"].sum())}
        for t in ("SMASH", "FLAG", "SURGE", "FLEX"):
            m = g["tier"] == t
            row[t.lower()] = int(m.sum()); row[t.lower() + "_hits"] = int(g.loc[m, "tier_hit"].sum())
        m = g["tier"] != ""
        light = np.array([(lights or {}).get((int(wk), str(i)), "") for i in g["pid"]], object)
        for c in ("green", "yellow", "red"):
            k = m.to_numpy() & (light == c)
            row[c] = int(k.sum()); row[c + "_hits"] = int(g["tier_hit"].to_numpy()[k].sum())
        out.append(row)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--train", type=int, metavar="SEASON", required=True, help="Learn the weekly weights for this season from every earlier one")
    m = train(ap.parse_args().train)
    print(f"Learned from {m['games']:,} player-games ({m['learned_from']}). Wrote {MODEL_PATH.name}.")
