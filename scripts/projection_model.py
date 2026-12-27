#!/usr/bin/env python3
"""
GridironOS projection model.

Predicts each player's stat line for an upcoming game from what was known before kickoff, then derives:
  - a projection in any league's scoring (the app applies the league's rules to the stat line)
  - a 90% range, measured from how far off past predictions really were
  - the chance of a breakout game

Nothing here uses results from the week being predicted.
"""

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

POSITIONS = ["QB", "RB", "WR", "TE"]
BOOM = {"QB": 24.0, "RB": 18.0, "WR": 18.0, "TE": 14.0}

# app stat key -> (nflverse column, full-PPR points per unit)
STATS = {
    "py": ("passing_yards", 0.04), "ptd": ("passing_tds", 4.0), "pi": ("passing_interceptions", -2.0),
    "pc": ("completions", 0.0), "pfd": ("passing_first_downs", 0.0),
    "ry": ("rushing_yards", 0.1), "rtd": ("rushing_tds", 6.0), "ra": ("carries", 0.0), "rfd": ("rushing_first_downs", 0.0),
    "re": ("receptions", 1.0), "rcy": ("receiving_yards", 0.1), "rct": ("receiving_tds", 6.0), "rcfd": ("receiving_first_downs", 0.0),
}
POS_STATS = {
    "QB": ["py", "ptd", "pi", "pc", "pfd", "ry", "rtd", "ra", "rfd"],
    "RB": ["ry", "rtd", "ra", "rfd", "re", "rcy", "rct", "rcfd"],
    "WR": ["re", "rcy", "rct", "rcfd", "ry", "rtd", "ra", "rfd"],
    "TE": ["re", "rcy", "rct", "rcfd"],
}
ROLL = ["ppr", "xfp", "snap", "targets", "carries", "attempts", "target_share", "air_yards_share", "wopr",
        "passing_yards", "passing_tds", "rushing_yards", "rushing_tds", "receptions", "receiving_yards", "receiving_tds"]
TEAM_FIX = {"LAR": "LA", "OAK": "LV", "SD": "LAC", "STL": "LA", "JAC": "JAX", "WSH": "WAS"}
OUT = {"Out", "Doubtful", "IR", "Injured Reserve", "PUP", "Suspended"}


def _norm(s: pd.Series) -> pd.Series:
    return s.astype(str).str.lower().str.replace(r"\s+(jr|sr|ii|iii|iv|v)\.?$", "", regex=True).str.replace(r"[^a-z0-9]", "", regex=True)


def build_table(stats: pd.DataFrame, snaps: pd.DataFrame, sched: pd.DataFrame, inj: pd.DataFrame,
                opp: Optional[pd.DataFrame], upcoming: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """One row per player-game with pre-game features. `upcoming` rows (player_id, name, position, team, season, week) have no result yet."""
    d = stats[stats["position"].isin(POSITIONS) & (stats["season_type"] == "REG")].copy()
    d = d[["player_id", "player_display_name", "position", "team", "season", "week", "fantasy_points_ppr", "targets",
           "attempts", "target_share", "air_yards_share", "wopr", "passing_epa"] + [c for c, _ in STATS.values()]]
    d["played"] = True
    if upcoming is not None and len(upcoming):
        u = upcoming.rename(columns={"name": "player_display_name"}).copy()
        u["played"] = False
        d = d.merge(u[["season", "week"]].drop_duplicates().assign(_x=1), on=["season", "week"], how="left")
        d = d[d["_x"].isna()].drop(columns="_x")  # never let a result from the target week in
        d = pd.concat([d, u[["player_id", "player_display_name", "position", "team", "season", "week", "played"]]], ignore_index=True)
    d["team"] = d["team"].replace(TEAM_FIX)
    d["ppr"] = d["fantasy_points_ppr"]
    d["nm"] = _norm(d["player_display_name"])

    if len(snaps):
        s = snaps.assign(nm=_norm(snaps["player"]), team=snaps["team"].replace(TEAM_FIX))
        s = s.groupby(["nm", "team", "season", "week"], as_index=False)["offense_pct"].max().rename(columns={"offense_pct": "snap"})
        d = d.merge(s, on=["nm", "team", "season", "week"], how="left")
    else:
        d["snap"] = np.nan
    if opp is not None and len(opp):
        o = opp[["season", "week", "player_id", "total_fantasy_points_exp"]].copy()
        o["season"] = o["season"].astype(int); o["week"] = o["week"].astype(float).astype("Int64").astype(float)
        o = o.dropna(subset=["player_id"]).groupby(["season", "week", "player_id"], as_index=False)["total_fantasy_points_exp"].sum()
        d = d.merge(o.rename(columns={"total_fantasy_points_exp": "xfp"}), on=["season", "week", "player_id"], how="left")
    else:
        d["xfp"] = np.nan

    # Game context: opponent, betting lines, rest, home field
    g = sched[sched["game_type"] == "REG"] if "game_type" in sched else sched
    h = pd.DataFrame({"season": g["season"], "week": g["week"], "team": g["home_team"], "opp": g["away_team"], "home": 1,
                      "imp": g["total_line"] / 2 + g["spread_line"] / 2, "spread": g["spread_line"], "total": g["total_line"],
                      "rest": g["home_rest"], "dome": g["roof"].isin(["dome", "closed"]).astype(int)})
    a = pd.DataFrame({"season": g["season"], "week": g["week"], "team": g["away_team"], "opp": g["home_team"], "home": 0,
                      "imp": g["total_line"] / 2 - g["spread_line"] / 2, "spread": -g["spread_line"], "total": g["total_line"],
                      "rest": g["away_rest"], "dome": g["roof"].isin(["dome", "closed"]).astype(int)})
    ctx = pd.concat([h, a], ignore_index=True)
    ctx["team"] = ctx["team"].replace(TEAM_FIX); ctx["opp"] = ctx["opp"].replace(TEAM_FIX)
    d = d.merge(ctx, on=["season", "week", "team"], how="left")

    # Player history (shifted, so a game never sees itself)
    d["t"] = d["season"] * 100 + d["week"]
    d = d.sort_values(["player_id", "t"]).reset_index(drop=True)
    pid = d["player_id"]
    grp = d.groupby("player_id", sort=False)
    new: Dict[str, pd.Series] = {}
    for c in ROLL:
        prev = grp[c].shift(1)
        new[c + "_l1"] = prev
        gp = prev.groupby(pid, sort=False)
        new[c + "_e2"] = gp.transform(lambda x: x.ewm(halflife=2, ignore_na=True).mean())
        new[c + "_e6"] = gp.transform(lambda x: x.ewm(halflife=6, ignore_na=True).mean())
    p = grp["ppr"].shift(1)
    new["ppr_sd"] = p.groupby(pid, sort=False).transform(lambda x: x.rolling(10, min_periods=3).std())
    new["ppr_max6"] = p.groupby(pid, sort=False).transform(lambda x: x.rolling(6, min_periods=2).max())
    new["games"] = grp.cumcount()
    new["ppr_sea"] = d.groupby(["player_id", "season"], sort=False)["ppr"].transform(lambda x: x.shift(1).expanding().mean())
    new["g_sea"] = d.groupby(["player_id", "season"], sort=False).cumcount()
    new["gap"] = (d["season"] * 18 + d["week"]) - grp["t"].shift(1).pipe(lambda x: (x // 100) * 18 + x % 100)
    new["moved"] = (d["team"] != grp["team"].shift(1)).astype(int)
    d = pd.concat([d, pd.DataFrame(new)], axis=1)
    # Share of last season's / recent boom weeks
    d["boom"] = np.where(d["ppr"].isna(), np.nan, (d["ppr"] >= d["position"].map(BOOM)).astype(float))
    d["boom_rate"] = d.groupby("player_id", sort=False)["boom"].transform(lambda x: x.shift(1).ewm(halflife=6, ignore_na=True).mean())

    # What the opponent has been giving up to this position, versus league average
    allowed = d[d["played"]].groupby(["opp", "position", "season", "week"], as_index=False).agg(al=("ppr", "sum"), alx=("xfp", "sum"))
    keys = d[["opp", "position", "season", "week"]].drop_duplicates().dropna()
    allowed = keys.merge(allowed, on=["opp", "position", "season", "week"], how="left").sort_values(["opp", "position", "season", "week"])
    for c in ("al", "alx"):
        allowed["def_" + c] = allowed.groupby(["opp", "position"])[c].transform(lambda x: x.shift(1).ewm(halflife=5, ignore_na=True).mean())
    d = d.merge(allowed.drop(columns=["al", "alx"]), on=["opp", "position", "season", "week"], how="left")

    # Injury report: the player's own tag, and usage left behind by teammates who are out
    d["q"] = 0.0; d["dnp"] = 0.0; d["vac_tgt"] = 0.0; d["vac_car"] = 0.0; d["qb_out"] = 0.0
    if inj is not None and len(inj):
        i = inj.copy(); i["team"] = i["team"].replace(TEAM_FIX)
        i = i.drop_duplicates(["gsis_id", "season", "week"], keep="last")
        tag = i[["gsis_id", "season", "week", "report_status", "practice_status"]].rename(columns={"gsis_id": "player_id"})
        d = d.merge(tag, on=["player_id", "season", "week"], how="left")
        d["q"] = d["report_status"].isin(["Questionable", "Doubtful"]).astype(float)
        d["dnp"] = np.select([d["practice_status"].fillna("").str.startswith("Did Not"), d["practice_status"].fillna("").str.startswith("Limited")], [2.0, 1.0], 0.0)
        outs = i[i["report_status"].isin(OUT)][["gsis_id", "team", "season", "week"]].rename(columns={"gsis_id": "player_id"})
        outs["t"] = (outs["season"] * 100 + outs["week"]).astype("int64")
        hist = d[d["played"]][["player_id", "t", "position", "target_share", "carries", "attempts"]].copy()
        hist["t"] = hist["t"].astype("int64")
        for c in ("target_share", "carries", "attempts"):
            hist[c] = hist.groupby("player_id")[c].transform(lambda x: x.ewm(halflife=4, ignore_na=True).mean())
        outs = pd.merge_asof(outs.sort_values("t"), hist.sort_values("t"), on="t", by="player_id", allow_exact_matches=False)
        outs = outs.dropna(subset=["position"])
        vac = outs.groupby(["team", "season", "week"], as_index=False).agg(
            v1=("target_share", "sum"), v2=("carries", "sum"), v3=("attempts", "max"))
        d = d.merge(vac, on=["team", "season", "week"], how="left")
        d["vac_tgt"] = d["v1"].fillna(0); d["vac_car"] = d["v2"].fillna(0); d["qb_out"] = (d["v3"].fillna(0) > 15).astype(float)
        d = d.drop(columns=["v1", "v2", "v3"])
    d["wk"] = d["week"]

    # Role: rank on his own team by expected points, whether it's rising, and how lucky recent scoring has been
    d["role_rank"] = d.groupby(["season", "week", "team", "position"])["xfp_e2"].rank(ascending=False)
    d["trend"] = d["xfp_e2"] - d["xfp_e6"]
    d["luck"] = d["ppr_e6"] - d["xfp_e6"]
    d["role_vs_team"] = d["xfp_e2"] / d["imp"]
    # Quality of the team's quarterback: the one throwing most going into the game
    d = d.sort_values(["player_id", "t"]).reset_index(drop=True)
    d["epa6"] = d.groupby("player_id", sort=False)["passing_epa"].shift(1).groupby(d["player_id"], sort=False).transform(
        lambda x: x.ewm(halflife=6, ignore_na=True).mean())
    qb = d[d["position"] == "QB"].sort_values("attempts_e2", ascending=False).drop_duplicates(["season", "week", "team"])
    qb = qb[["season", "week", "team", "epa6", "ppr_e6", "passing_yards_e6"]]
    qb.columns = ["season", "week", "team", "tqb_epa", "tqb_ppr", "tqb_yds"]
    return d.merge(qb, on=["season", "week", "team"], how="left")


FEATURES = [c + s for c in ROLL for s in ("_l1", "_e2", "_e6")] + [
    "ppr_sd", "ppr_max6", "games", "ppr_sea", "g_sea", "gap", "moved", "boom_rate", "home", "imp", "spread", "total", "rest", "dome",
    "def_al", "def_alx", "q", "dnp", "vac_tgt", "vac_car", "qb_out", "wk",
    "role_rank", "trend", "luck", "role_vs_team", "tqb_epa", "tqb_ppr", "tqb_yds"]

SOLID = {"QB": 18.0, "RB": 12.0, "WR": 12.0, "TE": 9.0}  # a game you were happy to have started
QUANTILES = [0.05, 0.2, 0.35, 0.5, 0.65, 0.8, 0.95]
SEEDS = (1, 2)

# The "recipe" is what self-tuning is allowed to change. tune_model.py tests alternatives every week.
DEFAULT_RECIPE = {"trees": 220, "leaves": 15, "min_child": 60, "tree_weight": 0.5, "half_life_seasons": 0}
RECIPE_OPTIONS = [
    DEFAULT_RECIPE,
    {**DEFAULT_RECIPE, "tree_weight": 0.35},
    {**DEFAULT_RECIPE, "tree_weight": 0.65},
    {**DEFAULT_RECIPE, "half_life_seasons": 3},
    {**DEFAULT_RECIPE, "half_life_seasons": 1.5},
    {**DEFAULT_RECIPE, "trees": 350, "leaves": 8},
    {**DEFAULT_RECIPE, "trees": 140},
]


def load_sources(seasons: List[int]) -> Dict[str, pd.DataFrame]:
    import nflreadpy as nfl

    def get(fn):
        try:
            return fn().to_pandas()
        except Exception as exc:
            print(f"Warning: a data source is unavailable ({str(exc)[:120]})")
            return pd.DataFrame()

    out = {
        "stats": nfl.load_player_stats(seasons=seasons, summary_level="week").to_pandas(),
        "sched": nfl.load_schedules(seasons=seasons).to_pandas(),
        "snaps": get(lambda: nfl.load_snap_counts(seasons=seasons)),
        "inj": get(lambda: nfl.load_injuries(seasons=seasons)),
        "opp": get(lambda: nfl.load_ff_opportunity(seasons=seasons, stat_type="weekly")),
    }
    return out


def _weights(tr: pd.DataFrame, recipe: Dict[str, Any]) -> Optional[np.ndarray]:
    hl = float(recipe.get("half_life_seasons") or 0)
    if hl <= 0:
        return None
    age = (tr["season"].max() * 18 + tr["week"].max() - tr["season"] * 18 - tr["week"]) / 18.0
    return np.power(0.5, age / hl).to_numpy()


def _lgb(X, y, Z, recipe, w, binary=False, trees=None, seeds=SEEDS):
    import lightgbm as lgb
    p = dict(objective="binary" if binary else "l2", learning_rate=0.03, num_leaves=8 if binary else int(recipe["leaves"]),
             min_child_samples=100 if binary else int(recipe["min_child"]), feature_fraction=0.5, bagging_fraction=0.8, bagging_freq=1,
             lambda_l2=5, verbose=-1, deterministic=True, force_row_wise=True)
    n = trees or (180 if binary else int(recipe["trees"]))
    return np.mean([lgb.train({**p, "seed": s}, lgb.Dataset(X, y, weight=w), n).predict(Z) for s in seeds], axis=0)


def _linear(X, y, Z, w, binary=False):
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression, RidgeCV
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    m = LogisticRegression(C=0.01, max_iter=500) if binary else RidgeCV(np.logspace(1, 4, 8))
    name = "logisticregression" if binary else "ridgecv"
    pipe = make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler(), m)
    pipe.fit(X, y, **({f"{name}__sample_weight": w} if w is not None else {}))
    return pipe.predict_proba(Z)[:, 1] if binary else pipe.predict(Z)


def usable(table: pd.DataFrame) -> pd.DataFrame:
    return table[table["played"] & (table["games"] >= 1) & table["ppr"].notna()]


def predict_points(train: pd.DataFrame, rows: pd.DataFrame, recipe: Dict[str, Any]) -> np.ndarray:
    """Full-PPR projection for `rows`, trained only on `train`."""
    out = np.full(len(rows), np.nan)
    for pos in POSITIONS:
        tr = train[train["position"] == pos]; m = (rows["position"] == pos).to_numpy()
        if not m.any():
            continue
        X, Z, w = tr[FEATURES], rows.loc[m, FEATURES], _weights(tr, recipe)
        tw = float(recipe["tree_weight"])
        out[m] = tw * _lgb(X, tr["ppr"], Z, recipe, w) + (1 - tw) * _linear(X, tr["ppr"], Z, w)
    return np.maximum(out, 0.0)


def predict_odds(train: pd.DataFrame, rows: pd.DataFrame, recipe: Dict[str, Any], bars: Dict[str, float]) -> np.ndarray:
    out = np.full(len(rows), np.nan)
    for pos in POSITIONS:
        tr = train[train["position"] == pos]; m = (rows["position"] == pos).to_numpy()
        if not m.any():
            continue
        y = (tr["ppr"] >= bars[pos]).astype(int)
        X, Z, w = tr[FEATURES], rows.loc[m, FEATURES], _weights(tr, recipe)
        out[m] = 0.5 * _lgb(X, y, Z, recipe, w, binary=True, seeds=(1,)) + 0.5 * _linear(X, y, Z, w, binary=True)
    return out


def simulate_odds(lines: List[Dict[str, float]], positions: np.ndarray, n: int = 3000) -> Tuple[np.ndarray, np.ndarray]:
    """Monte Carlo: play each game n times from the projected stat line. Returns (boom odds, solid odds) in full PPR.

    A shared swing covers game script and playing time; catches, carries and touchdowns are counted out,
    and yards vary with each touch.
    """
    rng = np.random.default_rng(7)
    boom, solid = np.zeros(len(lines)), np.zeros(len(lines))
    for i, l in enumerate(lines):
        g = lambda k: max(0.0, float(l.get(k, 0.0)))
        use = rng.gamma(6, 1 / 6, n)
        pts = 6.0 * rng.poisson((g("rtd") + g("rct")) * use)
        if g("ra") > 0:
            car = rng.poisson(g("ra") * use); k = np.maximum(car, 1) * 1.1
            pts = pts + 0.1 * car * g("ry") / max(g("ra"), 0.1) * rng.gamma(k, 1 / k)
        if g("re") > 0:
            rec = rng.poisson(g("re") * use); k = np.maximum(rec, 1) * 1.6
            pts = pts + rec + 0.1 * rec * g("rcy") / max(g("re"), 0.1) * rng.gamma(k, 1 / k)
        if positions[i] == "QB":
            pts = pts + 0.04 * g("py") * rng.gamma(10, 0.1, n) + 4.0 * rng.poisson(g("ptd") * rng.gamma(12, 1 / 12, n)) - 2.0 * rng.poisson(g("pi"), n)
        boom[i] = (pts >= BOOM[positions[i]]).mean(); solid[i] = (pts >= SOLID[positions[i]]).mean()
    return boom, solid


def _logit(p):
    p = np.clip(p, 1e-3, 1 - 1e-3)
    return np.log(p / (1 - p))


def _fit_blend(p: np.ndarray, sim: np.ndarray, y: np.ndarray) -> List[float]:
    """Blend learned odds with simulated odds, lined up with how often things really happened."""
    from sklearn.linear_model import LogisticRegression
    m = LogisticRegression(C=1.0).fit(np.c_[_logit(p), _logit(sim)], y)
    return [float(m.coef_[0][0]), float(m.coef_[0][1]), float(m.intercept_[0])]


def apply_blend(p, sim, w):
    return 1 / (1 + np.exp(-(w[0] * _logit(p) + w[1] * _logit(sim) + w[2])))


def blind_history(table: pd.DataFrame, recipe: Dict[str, Any], seasons: List[int]) -> pd.DataFrame:
    """Predict each season using only earlier seasons. Used to measure real-world error, never to train."""
    T = usable(table); out = []
    for y in seasons:
        tr, te = T[T["season"] < y], T[T["season"] == y].copy()
        if not len(te) or not len(tr):
            continue
        te["proj"] = predict_points(tr, te, recipe)
        te["p_boom"] = predict_odds(tr, te, recipe, BOOM)
        te["p_solid"] = predict_odds(tr, te, recipe, SOLID)
        te["s_boom"], te["s_solid"] = simulate_odds(stat_lines(tr, te, recipe), te["position"].to_numpy())
        out.append(te)
    return pd.concat(out, ignore_index=True)


def fit_calibration(hist: pd.DataFrame) -> Dict[str, Any]:
    cal: Dict[str, Any] = {"quantiles": QUANTILES, "range": {}, "boom": {}, "solid": {}}
    for pos in POSITIONS:
        c = hist[hist["position"] == pos].sort_values("proj")
        # Smaller groups at the top, where the stars are, so their range isn't guessed from ordinary starters
        cuts = (np.array([0, .125, .25, .375, .5, .625, .75, .86, .94, .98, 1]) * len(c)).astype(int)
        bins = [np.arange(a, b) for a, b in zip(cuts[:-1], cuts[1:])]
        q = np.array([np.quantile(c["ppr"].to_numpy()[b], QUANTILES) for b in bins])
        cal["range"][pos] = {"proj": [round(float(c["proj"].to_numpy()[b].mean()), 2) for b in bins],
                             "q": np.round(np.maximum.accumulate(np.maximum(q, 0), axis=0), 2).tolist()}
        cal["boom"][pos] = _fit_blend(c["p_boom"].to_numpy(), c["s_boom"].to_numpy(), (c["ppr"] >= BOOM[pos]).astype(int).to_numpy())
        cal["solid"][pos] = _fit_blend(c["p_solid"].to_numpy(), c["s_solid"].to_numpy(), (c["ppr"] >= SOLID[pos]).astype(int).to_numpy())
    cal["startsit"] = 0.0
    qs = ranges(hist, cal)
    z, win = pair_table(hist.assign(sd=spread(qs)))
    from sklearn.linear_model import LogisticRegression
    cal["startsit"] = float(LogisticRegression(C=1e6, fit_intercept=False).fit(np.r_[z, -z].reshape(-1, 1), np.r_[win, ~win]).coef_[0][0])
    return cal


def ranges(rows: pd.DataFrame, cal: Dict[str, Any]) -> np.ndarray:
    """Points at each quantile for every row."""
    out = np.zeros((len(rows), len(QUANTILES)))
    proj = rows["proj"].to_numpy(); pos = rows["position"].to_numpy()
    for p in POSITIONS:
        m = pos == p; r = cal["range"][p]; x = r["proj"]; q = np.array(r["q"])
        for k in range(len(QUANTILES)):
            v = np.interp(proj[m], x, q[:, k])
            # Beyond the highest group, move the whole range up with the projection instead of stretching it
            out[m, k] = v + np.maximum(0, proj[m] - x[-1])
    return out


def spread(q: np.ndarray) -> np.ndarray:
    return np.maximum(1.0, (q[:, -2] - q[:, 1]) / 1.683)  # 20th to 80th percentile as a standard deviation


def pair_table(x: pd.DataFrame, min_avg: float = 6.0) -> Tuple[np.ndarray, np.ndarray]:
    """Every same-week, same-position start/sit choice between fantasy-relevant players."""
    Z, W = [], []
    for _, g in x[x["ppr_sea"] >= min_avg].groupby(["season", "week", "position"]):
        p, a, s = g["proj"].to_numpy(), g["ppr"].to_numpy(), g["sd"].to_numpy()
        i, j = np.triu_indices(len(g), 1)
        k = np.abs(a[i] - a[j]) > 1e-9
        i, j = i[k], j[k]
        Z.append((p[i] - p[j]) / np.sqrt(s[i] ** 2 + s[j] ** 2)); W.append(a[i] > a[j])
    if not Z:  # week 1: nobody has a season average yet
        return np.array([]), np.array([], dtype=bool)
    return np.concatenate(Z), np.concatenate(W)


def start_confidence(z, slope):
    return 1 / (1 + np.exp(-slope * np.abs(z)))


def breakout_score(p_boom: np.ndarray) -> np.ndarray:
    """0-99 score read straight off the boom odds: 68 = flag (35%), 78 = smash (45%)."""
    return np.round(np.interp(p_boom, [0, 0.08, 0.20, 0.35, 0.45, 0.60, 0.80], [25, 40, 55, 68, 78, 90, 99]), 1)


# Breakouts: players who aren't stars yet. A season average at or above STAR means everyone already starts him.
STAR = {"QB": 18.0, "RB": 14.0, "WR": 14.0, "TE": 11.0}


def is_star(d: pd.DataFrame) -> np.ndarray:
    avg = d["ppr_sea"]
    if "ppr_e6" in d:  # Weeks 1-2: lean on last season's form until there is a real average
        avg = avg.where((d["week"] >= 3) & avg.notna(), d["ppr_e6"])
    return (avg.fillna(0) >= d["position"].map(STAR)).to_numpy()


def broke_out(d: pd.DataFrame) -> np.ndarray:
    """A breakout: a solid starter's game (QB 18+, RB/WR 12+, TE 9+) that also beats his own season average."""
    return ((d["ppr"] >= d["position"].map(SOLID)) & (d["ppr"] > d["ppr_sea"].fillna(0))).to_numpy()


def rise_score(odds: np.ndarray) -> np.ndarray:
    """0-99 breakout score read off the breakout odds: 68 = flag (50%), 78 = smash (60%)."""
    return np.round(np.interp(odds, [0, 0.10, 0.25, 0.50, 0.60, 0.75, 0.90], [25, 40, 52, 68, 78, 92, 99]), 1)


def _rise_inputs(d: pd.DataFrame) -> np.ndarray:
    num = lambda c: d[c].astype(float).fillna(0).to_numpy()
    solid, avg = _logit(num("c_solid")), num("ppr_sea")
    pos = np.column_stack([(d["position"] == p).astype(float) for p in POSITIONS])
    return np.column_stack([_logit(num("c_boom")), solid, num("proj"), avg, num("proj") - avg, num("trend"), num("vac_tgt"), num("vac_car"),
                            pos, pos * solid[:, None], pos * avg[:, None]])


def fit_rise(hist: pd.DataFrame) -> Dict[str, Any]:
    """Learn breakout odds from non-stars in blind past weeks. `hist` must come from calibrated()."""
    from sklearn.linear_model import LogisticRegression
    h = hist[~is_star(hist) & (hist["week"] >= 3).to_numpy()]
    X = _rise_inputs(h); mu, sd = X.mean(0), X.std(0) + 1e-9
    return {"mu": mu, "sd": sd, "m": LogisticRegression(C=0.3, max_iter=5000).fit((X - mu) / sd, broke_out(h))}


def rise_odds(rows: pd.DataFrame, rise: Dict[str, Any]) -> np.ndarray:
    return rise["m"].predict_proba((_rise_inputs(rows) - rise["mu"]) / rise["sd"])[:, 1]


def stat_lines(train: pd.DataFrame, rows: pd.DataFrame, recipe: Dict[str, Any]) -> List[Dict[str, float]]:
    """Projected stat line per player, scaled so it adds up to the projection in full PPR."""
    lines: List[Dict[str, float]] = [dict() for _ in range(len(rows))]
    for pos in POSITIONS:
        tr = train[train["position"] == pos]; idx = np.where((rows["position"] == pos).to_numpy())[0]
        if not len(idx):
            continue
        X, Z, w = tr[FEATURES], rows.iloc[idx][FEATURES], _weights(tr, recipe)
        cols = {s: np.maximum(0, _lgb(X, tr[STATS[s][0]].fillna(0), Z, recipe, w, trees=160, seeds=(1,))) for s in POS_STATS[pos]}
        gross = sum(cols[s] * max(0, STATS[s][1]) for s in cols); minus = sum(cols[s] * min(0, STATS[s][1]) for s in cols)
        f = np.clip((rows["proj"].to_numpy()[idx] - minus) / np.maximum(gross, 0.5), 0.6, 1.6)
        for n, i in enumerate(idx):
            lines[i] = {s: round(float(cols[s][n] * (1 if s == "pi" else f[n])), 2) for s in cols}
    return lines


def project_week(table: pd.DataFrame, recipe: Dict[str, Any], cal: Dict[str, Any]) -> pd.DataFrame:
    """Final numbers for the upcoming rows in `table`."""
    tr = usable(table); up = table[~table["played"]].copy().reset_index(drop=True)
    up["proj"] = predict_points(tr, up, recipe)
    up["line"] = stat_lines(tr, up, recipe)
    sims = dict(zip(("boom", "solid"), simulate_odds(up["line"].tolist(), up["position"].to_numpy())))
    for name, bars in (("boom", BOOM), ("solid", SOLID)):
        raw = predict_odds(tr, up, recipe, bars)
        up["p_" + name] = [float(apply_blend(r, m, cal[name][p])) for r, m, p in zip(raw, sims[name], up["position"])]
    up["p_solid"] = np.maximum(up["p_solid"], up["p_boom"])
    q = ranges(up, cal)
    up["pts_at"] = [np.round(r, 1).tolist() for r in q]
    up["score"] = breakout_score(up["p_boom"].to_numpy())
    return up


# ---------------------------------------------------------------- accuracy report

def summarize(rows: pd.DataFrame, slope: float) -> List[Dict[str, Any]]:
    """Weekly report card. Needs: week, position, ppr, proj, lo, hi, rise, boom, solid, sd, ppr_sea (season average going in)."""
    out = []
    d = rows.copy()
    bar = d["position"].map(BOOM); solid_bar = d["position"].map(SOLID)
    d["hit_boom"] = d["ppr"] >= bar; d["hit_solid"] = d["ppr"] >= solid_bar
    d["inside"] = (d["ppr"] >= d["lo"] - 0.05) & (d["ppr"] <= d["hi"] + 0.05)
    d["season"] = d.get("season", 0)
    d["star"] = d["star"].astype(bool) if "star" in d else is_star(d); d["hit_out"] = broke_out(d)
    for wk, g in d.groupby("week"):
        rising = g[~g["star"]]
        flag, smash, solid = rising[rising["rise"] >= 68], rising[rising["rise"] >= 78], g[g["solid"] >= 0.70]
        big = g[g["star"] & (g["boom"] >= 0.5)]
        z, win = pair_table(g)
        right, conf = (z > 0) == win, start_confidence(z, slope)
        avg = g[g["ppr_sea"].notna()]
        row = {
            "week": int(wk), "players": int(len(g)),
            "flags": int(len(flag)), "flag_hits": int(flag["hit_out"].sum()),
            "smash": int(len(smash)), "smash_hits": int(smash["hit_out"].sum()),
            "solid": int(len(solid)), "solid_hits": int(solid["hit_solid"].sum()),
            "rising": int(len(rising)), "breakouts": int(rising["hit_out"].sum()),
            "big": int(len(big)), "big_hits": int(big["hit_boom"].sum()),
            "booms": int(g["hit_boom"].sum()), "in_range": int(g["inside"].sum()),
            "miss_sum": round(float((avg["proj"] - avg["ppr"]).abs().sum()), 1),
            "avg_miss_sum": round(float((avg["ppr_sea"] - avg["ppr"]).abs().sum()), 1), "miss_n": int(len(avg)),
            "pairs": int(len(z)), "pairs_right": int(right.sum()),
            "sure": int((conf >= 0.8).sum()), "sure_right": int(right[conf >= 0.8].sum()),
        }
        if "v31" in g and g["v31"].notna().any():
            old = rising[rising["v31"] >= 68]
            row["v31_flags"], row["v31_hits"] = int(len(old)), int(old["hit_out"].sum())
        out.append(row)
    return out


def calibrated(hist: pd.DataFrame, cal: Dict[str, Any]) -> pd.DataFrame:
    h = hist.copy()
    q = ranges(h, cal)
    h["lo"], h["hi"], h["sd"] = q[:, 0], q[:, -1], spread(q)
    for n in ("boom", "solid"):
        h["c_" + n] = 0.0
        for p in POSITIONS:
            m = h["position"] == p
            h.loc[m, "c_" + n] = apply_blend(h.loc[m, "p_" + n].to_numpy(), h.loc[m, "s_" + n].to_numpy(), cal[n][p])
    h["solid"] = np.maximum(h["c_solid"], h["c_boom"])
    h["boom"] = h["c_boom"]
    h["score"] = breakout_score(h["c_boom"].to_numpy())
    return h


def run_for_radar(players: List[Dict[str, Any]], season: int, week: int, recipe: Dict[str, Any],
                  late_outs: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Adds model numbers to each radar player in place. Returns the season's blind backtest and calibration."""
    src = load_sources(list(range(season - 7, season + 1)))
    # Only finished games from before the target week may be used
    for k in ("stats", "snaps", "opp"):
        d = src[k]
        if len(d):
            s, w = d["season"].astype(int), pd.to_numeric(d["week"], errors="coerce")
            src[k] = d[(s < season) | (w < week)]
    if late_outs:
        extra = pd.DataFrame(late_outs)
        src["inj"] = pd.concat([src["inj"], extra], ignore_index=True) if len(src["inj"]) else extra.assign(practice_status="")
    up = pd.DataFrame([{"player_id": p["id"], "name": p["name"], "position": p["pos"], "team": p["team"],
                        "season": season, "week": week} for p in players])
    table = build_table(src["stats"], src["snaps"], src["sched"], src["inj"], src["opp"], up)
    hist = blind_history(table, recipe, list(range(season - 4, season + 1)))
    cal = fit_calibration(hist)
    res = project_week(table, recipe, cal)
    res["c_boom"], res["c_solid"] = res["p_boom"], res["p_solid"]
    res["star"] = is_star(res)
    res["rise"] = rise_odds(res, fit_rise(calibrated(hist, cal)))
    res["rise_score"] = rise_score(res["rise"].to_numpy())
    res = res.set_index("player_id")
    for p in players:
        r = res.loc[p["id"]]
        q = r["pts_at"]
        p["raw"] = {**{k: 0.0 for k in STATS}, **{k: p["raw"].get(k, 0.0) for k in ("p40", "r40", "c40", "fm")}, **r["line"]}
        p["model"] = {
            "proj": round(float(r["proj"]), 1), "q": q, "lo": q[0], "hi": q[-1], "sd": round(float(spread(np.array([q]))[0]), 2),
            "boom": round(float(r["p_boom"]), 3), "solid": round(float(r["p_solid"]), 3), "score": float(r["score"]),
            # Stars are listed apart: breakout flags are only for players who aren't stars yet
            "star": bool(r["star"]), "rise": round(float(r["rise"]), 3), "rise_score": float(r["rise_score"]),
            "avg": None if pd.isna(r["ppr_sea"]) else round(float(r["ppr_sea"]), 1),
        }
    prior, now = hist[hist["season"] < season], hist[hist["season"] == season]
    backtest = []
    if len(now):
        # Grade this season with settings learned only from earlier seasons
        cal_prior = fit_calibration(prior)
        graded = calibrated(now, cal_prior)
        graded["rise"] = rise_score(rise_odds(graded, fit_rise(calibrated(prior, cal_prior))))
        backtest = summarize(graded, cal_prior["startsit"])
    return {"startsit_slope": round(cal["startsit"], 4), "backtest": backtest, "trained_games": int(len(usable(table)))}
