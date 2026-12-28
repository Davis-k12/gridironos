"""Tests the engine on past seasons whose next three years are known, and refits the projection step.

    python -m dynasty.backtest          (from the scripts folder) report only
    python -m dynasty.backtest --save   also rewrite fit.json
Change a number in config.py, run this, and see whether the average miss went up or down.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C, engine as E
from .data import load, snapshot

LG = C.LEAGUE
FIT = Path(__file__).with_name("fit.json")


def fit(snaps, years, last):
    """Straight lines from blend to next-season PPG and games, for 1, 2 and 3 years out."""
    prior, F = {}, {}
    scales = {y: E.scale(snaps[y], LG, [y, y - 1, y - 2]) for y in snaps}
    for p in C.POS:
        xy = [(E.draft_score(q["pick"]), 100 * E.points(q["seasons"][y], LG["scoring"], p) / q["seasons"][y]["g"] / scales[y][p]["ppg"])
              for y in range(min(years), last + 1) for q in snaps[y]
              if q["pos"] == p and q["draft_year"] == y and y in q["seasons"] and q["seasons"][y]["g"] >= 4]
        b, a = np.polyfit(*zip(*xy), 1); prior[p] = [round(float(a), 2), round(float(b), 4)]
    for p in C.POS:
        F[p] = []
        for k in (1, 2, 3):
            m = []
            for y in years:
                if y + k > last: continue
                for q in snaps[y]:
                    if q["pos"] != p: continue
                    c = E.composite(E.components(q, scales[y], LG, y, {"prior": prior}))
                    if c <= 25: continue
                    r = q["seasons"].get(y + k); g = r["g"] if r else 0
                    m.append((c, E.age_curve(p, q["age"] + k) / E.age_curve(p, q["age"]), g,
                              E.points(r, LG["scoring"], p) / g / scales[y][p]["ppg"] if g else 0))
            c, ar, g, v = np.array(m).T; ok = g >= 4
            X = np.c_[ar[ok], ar[ok] * c[ok] / 100]; co = np.linalg.lstsq(X, v[ok], rcond=None)[0]; g1, g0 = np.polyfit(c, g, 1)
            F[p].append({"a": round(float(co[0]), 4), "b": round(float(co[1]), 4), "sd": round(float(np.std(v[ok] - X @ co)), 4),
                         "g0": round(float(g0), 2), "g1": round(float(g1), 4)})
    return {"prior": prior, "age_ratio": True, "years": F}


def ranks(x): return pd.Series(x).rank().to_numpy()      # ties share a rank


def report(snaps, F, years):
    print("Tested on", years[0], "to", years[-1], "- a season the fit never saw. Miss = average 3-year points off.")
    for p in C.POS:
        a, m, n = [], [], []
        for y in years:
            sc = E.scale(snaps[y], LG, [y, y - 1, y - 2]); k = sc[p]; A = []
            for q in snaps[y]:
                if q["pos"] != p: continue
                pts = lambda s: max(0, E.points(q["seasons"][s], LG["scoring"], p) / q["seasons"][s]["g"] - k["replacement"]) * q["seasons"][s]["g"] if s in q["seasons"] else 0
                comp = E.composite(E.components(q, sc, LG, y, F))
                A.append((sum(pts(y + j) for j in (1, 2, 3)), sum(v["vorp"] for v in E.project(p, comp, q["age"], sc, F)), 3 * pts(y)))
            A = np.array(A); keep = np.unique(np.concatenate([np.argsort(-A[:, j])[:60] for j in range(3)]))
            a += list(A[keep, 0]); m += list(A[keep, 1]); n += list(A[keep, 2])
        a, m, n = map(np.array, (a, m, n)); f = lambda z: (np.corrcoef(ranks(z), ranks(a))[0, 1], abs(z - a).mean())
        print("%s  engine: ranking %.2f, miss %.0f   |  last season x3: ranking %.2f, miss %.0f" % ((p,) + f(m) + f(n)))


def main():
    raw = load(range(2012, 2027)); snaps = {y: snapshot(raw, y) for y in range(2014, 2027)}
    report(snaps, fit(snaps, range(2014, 2019), 2021), range(2021, 2024))
    if "--save" in sys.argv:
        F = fit(snaps, range(2014, 2026), 2026)
        F["classes"] = [[[q["pos"], q["pick"], round(q["age"], 1)] for q in snaps[y] if q["draft_year"] == y and q["pick"]] for y in range(2015, 2027)]
        FIT.write_text(json.dumps(F, separators=(",", ":"))); print("Saved", FIT)


if __name__ == "__main__": main()
