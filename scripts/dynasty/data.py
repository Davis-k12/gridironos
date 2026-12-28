"""Turns nflverse tables into the player records the engine reads. Free data, no keys."""
import nflreadpy as nfl
import numpy as np
import pandas as pd

from . import config as C
from .engine import STATS

# Cap share that counts as 100: about what the three biggest deals at each position take up
CAP_TOP = {"QB": .20, "RB": .07, "WR": .13, "TE": .065}
REAL = {"pass_yd": ["passing_yards"], "pass_td": ["passing_tds"], "int": ["passing_interceptions"], "pass_fd": ["passing_first_downs"],
        "pass_2pt": ["passing_2pt_conversions"], "cmp": ["completions"], "rush_yd": ["rushing_yards"], "rush_td": ["rushing_tds"],
        "rush_fd": ["rushing_first_downs"], "rush_2pt": ["rushing_2pt_conversions"], "rec": ["receptions"], "rec_yd": ["receiving_yards"],
        "rec_td": ["receiving_tds"], "rec_fd": ["receiving_first_downs"], "rec_2pt": ["receiving_2pt_conversions"],
        "fum_lost": ["rushing_fumbles_lost", "receiving_fumbles_lost", "sack_fumbles_lost"]}
EXPECTED = {"pass_yd": "pass_yards_gained_exp", "pass_td": "pass_touchdown_exp", "int": "pass_interception_exp", "pass_fd": "pass_first_down_exp",
            "pass_2pt": "pass_two_point_conv_exp", "cmp": "pass_completions_exp", "rush_yd": "rush_yards_gained_exp", "rush_td": "rush_touchdown_exp",
            "rush_fd": "rush_first_down_exp", "rush_2pt": "rush_two_point_conv_exp", "rec": "receptions_exp", "rec_yd": "rec_yards_gained_exp",
            "rec_td": "rec_touchdown_exp", "rec_fd": "rec_first_down_exp", "rec_2pt": "rec_two_point_conv_exp"}


def load(years):
    """Season stat lines, usage, birth dates, draft slots and contracts for every skill player."""
    years = list(years)
    st = nfl.load_player_stats(years).to_pandas()
    st = st[(st.season_type == "REG") & st.position.isin(C.POS + ["FB"])].copy()
    st["position"] = st.position.replace("FB", "RB")
    add = lambda cols: sum(st[c].fillna(0) for c in cols)
    d = pd.DataFrame({k: add(v) for k, v in REAL.items()})
    d["id"], d["s"], d["tm"], d["w"] = st.player_id, st.season, st.team, st.week
    d["use"], d["att"] = add(["targets", "carries"]), add(["attempts", "carries"])
    g = d.groupby(["s", "w", "tm"])
    d["share"] = np.where(st.position == "QB", d.att / g.att.transform("sum").clip(lower=1), d.use / g.use.transform("sum").clip(lower=1))
    k = d.groupby(["id", "s"])
    line, share, played = k[STATS].sum().to_dict("index"), k.share.mean().to_dict(), k.size().to_dict()

    op = nfl.load_ff_opportunity(years, stat_type="weekly").to_pandas()
    e = pd.DataFrame({k: op[v].fillna(0) if v in op else 0.0 for k, v in EXPECTED.items()})
    e["id"], e["s"] = op.player_id, op.season.astype(int)
    exp = e.groupby(["id", "s"]).sum().to_dict("index")

    pl = nfl.load_players().to_pandas().dropna(subset=["gsis_id"]).drop_duplicates("gsis_id")
    link = pl.dropna(subset=["pfr_id"]).drop_duplicates("pfr_id").set_index("pfr_id").gsis_id
    sn = nfl.load_snap_counts([y for y in years if y >= 2013]).to_pandas()
    sn = sn[(sn.game_type == "REG") & (sn.offense_snaps > 0)]
    sn = sn.assign(id=sn.pfr_player_id.map(link)).groupby(["id", "season"]).offense_pct.agg(["mean", "size"]).to_dict("index")

    seasons = {}
    for (i, s), r in line.items():
        m = sn.get((i, s))
        rec = {k: float(v) for k, v in r.items()}
        rec.update(g=int(max(played[i, s], m["size"] if m else 0)), snap=float(m["mean"]) if m else 0.0, share=float(share[i, s]),
                   exp={k: float(v) for k, v in exp.get((i, s), {}).items()})
        seasons.setdefault(i, {})[int(s)] = rec
    ct = nfl.load_contracts().to_pandas()
    ct = ct[ct.gsis_id.notna() & (ct.year_signed > 0)].sort_values("year_signed")
    deals = {i: g[["year_signed", "years", "apy_cap_pct"]].fillna(0).values.tolist() for i, g in ct.groupby("gsis_id")}
    pos = st.groupby("player_id").position.agg(lambda x: x.mode()[0]).to_dict()
    return {"seasons": seasons, "deals": deals, "pos": pos, "people": pl.set_index("gsis_id"), "week": int(st[st.season == max(years)].week.max() if (st.season == max(years)).any() else 0)}


def snapshot(raw, now):
    """Every player as he stood after season `now`: last three seasons, age, draft slot, contract."""
    out, ppl = [], raw["people"]
    pick = ppl[ppl.position.isin(C.POS + ["FB"]) & ppl.draft_year.isin([now, now + 1])].index
    ids = {i for i, s in raw["seasons"].items() if now in s or now - 1 in s} | set(pick)
    for i in sorted(ids):
        if i not in ppl.index: continue
        r = ppl.loc[i]; p = raw["pos"].get(i) or r.position.replace("FB", "RB")
        if pd.isna(r.birth_date) or p not in C.POS: continue
        dy = r.draft_year if pd.notna(r.draft_year) else r.rookie_season
        if pd.notna(dy) and dy > now + 1: continue
        c = [x for x in raw["deals"].get(i, []) if x[0] <= now]; last = c[-1] if c else None
        out.append({"key": i, "name": r.display_name, "pos": p,
                    "age": round((pd.Timestamp(now, 9, 1) - pd.Timestamp(r.birth_date)).days / 365.25, 2),
                    "pick": int(r.draft_pick) if pd.notna(r.draft_pick) else None, "draft_year": int(dy) if pd.notna(dy) else None,
                    "cap": round(min(100, 100 * last[2] / CAP_TOP[p]), 1) if last else 0.0,
                    "years_left": int(last[0] + last[1] - 1 - now) if last else 0,
                    "rookie_deal": bool(last and pd.notna(r.draft_year) and last[0] <= r.draft_year),
                    "seasons": {s: v for s, v in raw["seasons"].get(i, {}).items() if s <= now + 3}})
    return out
