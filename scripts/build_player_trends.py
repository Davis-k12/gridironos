#!/usr/bin/env python3
"""Recent form, role changes, steadiness and what is left on the schedule, for the live tags and the chop tools.

Writes data/player_trends.json. NFL data only, no league data.
  players: { nfl id: { l3: per-game line over the last three weeks, n: games in it, snap/tgt: [last 3 games, the 3 before], vol } }
  teams:   { team: [[week, opponent], ...] }   games left, this week first. A missing week is a bye.
  def:     { team: { pos: how much of a normal game that defense allows } }"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd
from build_player_ids import save_if_changed

DATA = Path(__file__).resolve().parents[1] / "data"
POS = ["QB", "RB", "WR", "TE"]
LAST_FANTASY_WEEK = 17
RAW = {"py": "passing_yards", "ptd": "passing_tds", "pi": "passing_interceptions", "pc": "completions", "pfd": "passing_first_downs", "ra": "carries", "ry": "rushing_yards",
       "rtd": "rushing_tds", "rfd": "rushing_first_downs", "re": "receptions", "rcy": "receiving_yards", "rct": "receiving_tds", "rcfd": "receiving_first_downs"}

# How much a player's weekly scores normally swing at his scoring level: base + slope x points a game (2022-26, 8+ games).
NORMAL_SWING = {"QB": (5.97, .094), "RB": (3.84, .264), "WR": (3.16, .340), "TE": (2.78, .358)}
# What next year's extra swing looks like, given this year's. Boom-or-bust barely repeats by itself (0.12 correlation), so most of it is ignored.
# For WR and TE the makeup of the points helps (blind-tested 0.25 and 0.20): touchdown-heavy and deep-ball players swing more, catch-heavy players less.
SWING = {"QB": dict(past=.15), "RB": dict(past=.05),
         "WR": dict(past=.013, td=.290, rec=-.275, deep=.0086, base=-.0556), "TE": dict(past=.065, td=.129, rec=-.362, deep=-.0022, base=.1221)}


def swing(g, pos):
    """Expected extra weekly swing for next games. 0.05 = 5% more up and down than a normal player who scores this much."""
    pts = g["fantasy_points_ppr"].astype(float); m = pts.mean()
    if len(pts) < 8 or m < 5: return None
    a, b = NORMAL_SWING[pos]; k = SWING[pos]; tot = max(1.0, pts.sum()); tg = max(1.0, g["targets"].sum())
    td = 6 * (g["rushing_tds"].sum() + g["receiving_tds"].sum()) + 4 * g["passing_tds"].sum()
    deep = float(np.clip(g["receiving_air_yards"].sum() / tg, -2, 18))
    v = k.get("base", 0) + k["past"] * (pts.std() / (a + b * m) - 1) + k.get("td", 0) * td / tot + k.get("rec", 0) * g["receptions"].sum() / tot + k.get("deep", 0) * deep
    return round(float(np.clip(v, -.2, .2)), 3)


def build(season, week):
    import nflreadpy as nfl
    s = nfl.load_player_stats([season - 1, season]).to_pandas()
    s = s[(s["season_type"] == "REG") & s["position"].isin(POS)].copy()
    s = s[(s["season"] < season) | (s["week"] < week)]
    now = s[s["season"] == season].copy()
    if now.empty: raise RuntimeError("no finished games yet")
    s[list(RAW.values()) + ["targets", "receiving_air_yards"]] = s[list(RAW.values()) + ["targets", "receiving_air_yards"]].fillna(0)
    now = s[s["season"] == season].copy()
    now["share"] = now["targets"] / now.groupby(["team", "week"])["targets"].transform("sum").clip(lower=1) * 100
    ids = json.loads((DATA / "player_ids.json").read_text()); c = {n: i for i, n in enumerate(ids["columns"])}
    pfr = {r[c["pfr"]]: r[c["key"]] for r in ids["players"] if r[c["pfr"]]}
    n = nfl.load_snap_counts([season]).to_pandas(); n = n[(n["game_type"] == "REG") & (n["offense_snaps"] > 0) & (n["week"] < week)].copy()
    n["id"] = n["pfr_player_id"].map(pfr)
    snaps = {k: g.sort_values("week")["offense_pct"].tolist() for k, g in n.dropna(subset=["id"]).groupby("id")}

    def halves(v, scale=1):
        """Average of the last three games and of the three before. Needs two games on each side."""
        a, b = v[-3:], v[-6:-3]
        return [round(float(np.mean(a)) * scale, 1), round(float(np.mean(b)) * scale, 1)] if len(b) >= 2 else None

    out, old = {}, {k: g for k, g in s[s["season"] == season - 1].groupby("player_id")}
    for pid, g in now.groupby("player_id"):
        g = g.sort_values("week"); pos = g["position"].iloc[-1]; last = g[g["week"] >= week - 3]
        x = {"n": int(len(last))}
        if len(last): x["l3"] = {k: round(float(last[v].mean()), 2) for k, v in RAW.items() if last[v].abs().sum() > 0}
        for k, v in (("snap", halves(snaps.get(pid, []), 100)), ("tgt", halves(g["share"].tolist()))):
            if v: x[k] = v
        v = swing(g, pos); v = v if v is not None else swing(old[pid], pos) if pid in old else None
        if v is not None: x["vol"] = v
        out[pid] = x
    for pid, g in old.items():
        if pid not in out:
            v = swing(g, g["position"].iloc[-1])
            if v is not None: out[pid] = {"n": 0, "vol": v}

    sch = nfl.load_schedules([season]).to_pandas(); sch = sch[sch["game_type"] == "REG"]
    end = max(week, LAST_FANTASY_WEEK); teams = {}
    for r in sch[(sch["week"] >= week) & (sch["week"] <= end)].sort_values("week").to_dict("records"):
        for a, b in ((r["home_team"], r["away_team"]), (r["away_team"], r["home_team"])): teams.setdefault(a, []).append([int(r["week"]), b])
    dfn = {}
    for pos in POS:
        t = now[now["position"] == pos].groupby(["opponent_team", "week"])["fantasy_points_ppr"].sum().groupby("opponent_team").agg(["mean", "count"])
        avg = t["mean"].mean()
        # Half the gap from average is kept, and less than that early in the season
        for team, r in t.iterrows(): dfn.setdefault(team, {})[pos] = round(float(1 + (r["mean"] / avg - 1) * .5 * r["count"] / (r["count"] + 4)), 3)
    body = {"season": int(season), "week": int(week), "last_week": int(end), "players": out, "teams": teams, "def": dfn}
    changed = save_if_changed(DATA / "player_trends.json", body)
    print(f"Player trends: {len(out)} players, week {week}, {'updated' if changed else 'no change'}")
    return body


if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("--season", type=int, default=2026); a.add_argument("--week", type=int, required=True); o = a.parse_args()
    build(o.season, o.week)
