#!/usr/bin/env python3
"""Checks the breakout engine on small made-up seasons. No download. Run: python3 tests/test_breakout_engine.py"""
import re, sys
from pathlib import Path
import numpy as np
import pandas as pd

R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "scripts")); sys.dont_write_bytecode = True
import breakout_engine as E

col = lambda *v: np.array(v, float)[:, None]


def test_memory():
    q = 0.5 ** (1 / 6); z = np.zeros(4, int); s = np.array([1, 1, 2, 2]); u = np.ones(4, bool); v = col(10, 20, 30, 40); base = col(11, 11, 11, 11)
    a = E.fade(v, z, s, base, u, blend=False)[:, 0]
    assert round(q, 4) == 0.8909 and np.isnan(a[0]) and np.isclose(a[2], (20 + q * 10) / (1 + q))
    p = .75 * 15 + .25 * 11; b = E.fade(v, z, s, base, u)[:, 0]          # last season's share: 100%, then 75%
    assert np.isclose(b[2], p) and np.isclose(b[3], .75 * p + .25 * (30 + q * 20 + q * q * 10) / (1 + q + q * q))
    w = v.copy(); w[3] = 999; assert np.allclose(E.fade(w, z, s, base, u)[1:], E.fade(v, z, s, base, u)[1:])      # a game never sees itself
    full, raw, four = E.season_window(col(1, 2, 3, 4, 5, 6), np.zeros(6, int), np.ones(6, int), col(*[0] * 6), np.array([1, 1, 0, 1, 1, 1], bool))
    assert np.isclose(raw[5, 0], 3) and np.isclose(full[5, 0], 3)       # the injury exit (3) is skipped


def rows(week, team="AAA", **k):
    return pd.DataFrame([dict(season=2030, week=week, pid=p, name=p, position=pos, team=team, long_xfp=x, xfp=x, played=True) for p, (pos, x) in k.items()])


def test_open_jobs():
    """Every missing teammate at the position counts, whenever he went down, and all of them are listed."""
    team = dict(One=("WR", 16.), Two=("WR", 12.), Three=("WR", 9.), Four=("WR", 3.), Back=("RB", 14.))
    d = pd.concat([rows(1, **team)] + [rows(w, **{k: v for k, v in team.items() if k != "One"}) for w in range(2, 12)] + [rows(12, Four=team["Four"], Back=team["Back"])], ignore_index=True)
    ro = pd.DataFrame([dict(season=2030, week=w, team="AAA", gsis_id=p, position="WR", status="ACT" if p in ("Four", "Back") else "RES") for w in (11, 12, 13) for p in ("One", "Four", "Old", "Two", "Three", "Back")])
    old = pd.DataFrame([dict(season=2029, week=17, pid="Old", name="Old", position="WR", team="AAA", long_xfp=8., xfp=8., played=True)])
    d = pd.concat([old, d], ignore_index=True); src = dict(rosters=ro, inj=pd.DataFrame(dict(season=[2030], week=[12], gsis_id=["Back"], report_status=["Questionable"])))
    x = E._open_jobs(d, src, set(), (2030, 12)); f = x[(x.pid == "Four") & (x.week == 12)].iloc[0]
    assert f.opened == "One, Two, Three, Old", f.opened                    # One has been out 11 weeks, Old since before Week 1
    assert np.isclose(f.vac, 16 + 12 + 9 + 8) and f.line == 1 and x[(x.pid == "Back") & (x.week == 12)].iloc[0].vac == 0
    g = E._open_jobs(d, {**src, "rosters": ro[~ro.gsis_id.isin(["One", "Two"])]}, set(), (2030, 12)); assert g[(g.pid == "Four") & (g.week == 12)].iloc[0].opened == "Two (left team), Three, Old"    # One left 11 weeks ago
    k = E._open_jobs(pd.concat([d, rows(13, Four=team["Four"], Two=team["Two"], Three=team["Three"])], ignore_index=True), {**src, "rosters": ro[ro.week < 13]}, {"One"}, (2030, 13))
    assert k[(k.pid == "Four") & (k.week == 13)].iloc[0].opened.startswith("One")


def test_tiers():
    n = 7; d = pd.DataFrame(dict(position=["RB"] * n, known=True, main=[1, 1, 1, 1, 1, 0, 1], star=[1, 1, 1, 0, 0, 0, 1], quiet=[0, 0, 0, 1, 0, 1, 0], hit=False, hit_surge=True, hit_useful=True)); d[["main", "star", "quiet"]] = d[["main", "star", "quiet"]].astype(bool)
    for c in E.main_inputs("RB") + E.SURGE: d[c] = 0.
    want = dict(p=[.55, .549, .449, .2, .2, .9, .2], p_useful=[.9, .9, .9, .6, .5, .9, .9], p_surge=[0, 0, 0, .3, .9, .3, .9]); odds, tree = E._odds, E._tree_odds; seq = iter(["p", "p_useful", "p_surge"])
    try:
        E._odds = lambda m, X: np.array(want[next(seq)] if len(X) == n else [.3, .3]); E._tree_odds = lambda *a: np.array([.3, .3])
        t = E.predict_weekly(d, dict(**{k: {"RB": {}} for k in ("break", "useful")}, surge={"RB": dict(trees=[], fill=[])}))
    finally: E._odds, E._tree_odds = odds, tree
    assert list(t.tier) == ["SMASH", "FLAG", "", "SURGE", "FLEX", "SURGE", ""], list(t.tier)
    assert list(t.tier_hit) == [False, False, False, True, True, True, False]


def season(pts, weeks=None, pid="A", pos="RB"):
    weeks = weeks or range(1, len(pts) + 1)
    return pd.DataFrame([dict(season=2030, week=w, pid=pid, position=pos, team="AAA", ppr=float(p), xfp=float(p), snap=.6, snaps=40., tgt=4., car=12., att=0., recyds=20., ryds=50., pyds=0., rz=2., yaco=30., db=0., db_epa=0., played=True) for w, p in zip(weeks, pts)])


def test_breakout_year():
    cuts = {p: {c: 0. for c in E.WHY[p]} for p in E.POS}; who = lambda score, listed: pd.DataFrame([dict(pid="A", position="RB", score=score, listed=listed)])
    st = lambda pts, wk, score=0., listed=True, weeks=None: E.year_status(who(score, listed), season(pts, weeks), 2030, wk, cuts).get("A")
    assert st([5, 5, 5], 3)["on"] and not st([1, 1, 1], 4, -2)["on"]                      # the preseason list holds through Week 3, then live odds decide
    a = st([15, 12, 15], 4); assert a["on"] and a["why"] == ["TPRR", "YAC/carry", "Red-zone share"] and st([15, 12, 15], 4, 0., False)["on"]   # earned in season too
    assert not st([15, 15], 5)["on"]                                                       # fewer than 3 games by Week 4: off
    g = st([14, 14, 14, 14, 2, 2], 7); assert g["grad"] == 4 and not g["on"] and st([14, 14, 14, 14], 5)["grad"] == 4      # graduates and never comes back
    assert st([14, 14, 14, 13.9], 5)["grad"] is None and st([14, 14, 14], 4)["grad"] is None
    assert not st([12] * 13, 14)["on"] and st([12] * 12, 13)["on"]                         # badges stop after Week 13
    assert np.isclose(E.live_score(0, 3, 1, 1, .5), 1 / (1 + np.exp(2.65311 - 1.35923 - 1.23728 + .5 * .16964)))
    assert E.PRESEASON["start"] == 0.39503 and E.PRESEASON["rank"] == -2.34211 and (E.YEAR_AT, E.YEAR_LIST) == (.26, 20)


def test_report():
    d = pd.DataFrame(dict(week=1, pid=list("abcd"), hit=[1, 0, 0, 1], tier=["SMASH", "SMASH", "FLEX", ""], tier_hit=[True, False, True, False])); r = E.report(d, {(1, "a"): "green", (1, "c"): "red", (1, "d"): "green"})[0]
    assert (r["smash"], r["smash_hits"], r["flex"], r["flex_hits"], r["flag"], r["booms"]) == (2, 1, 1, 1, 0, 2) and (r["green"], r["green_hits"], r["red"]) == (1, 1, 1)


def test_one_engine():
    """Nothing from the old formula is left in the app or the pipeline."""
    for f in [R / "index.html", R / "sw.js", *(R / "js").glob("*.js"), *(R / "scripts").glob("*.py"), *(R / "functions").rglob("*.js")]:
        for i, l in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "the database column" in l: continue
            assert not re.search(r"v3\.?1|baseV30|computeV31|cleanThreshold|NO FLAG|Missed by the original", l, re.I), f"{f.name}:{i}: {l.strip()[:90]}"


if __name__ == "__main__":
    t = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for f in t: f()
    print(f"breakout engine: {len(t)} passed")
