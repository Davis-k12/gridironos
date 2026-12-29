#!/usr/bin/env python3
"""Draft and valuation check for every draft room. One command from the project folder:

    python3 tests/verify_draft.py              everything (a few minutes, 100 drafts of each kind)
    python3 tests/verify_draft.py --drafts 10  quicker look
    python3 tests/verify_draft.py --save       also store today's accuracy as the floor for later runs

Ends with exit code 1 if anything fails. Nothing here is shown in the app or changes its data.
Past rankings are read from a public archive while it runs and are never saved in this project. If the archive
cannot be reached, point FF_ARCHIVE at a copy of github.com/dynastyprocess/data/files, or that part is marked NOT RUN."""
import argparse, json, os, subprocess, sys, time
from pathlib import Path

R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "scripts")); sys.dont_write_bytecode = True
BASE = Path(__file__).with_name("verify_baseline.json")
POS, TOP, DEEP = ["QB", "RB", "WR", "TE"], {"QB": 12, "RB": 24, "WR": 24, "TE": 12}, {"QB": 32, "RB": 60, "WR": 72, "TE": 32}
YEARS, NOTES, CHECKS = range(2021, 2027), [], []


def check(group, name, ok, detail=""): CHECKS.append((group, name, ok, detail))


def table(title, head, rows, note=""):
    rows = [[str(c) for c in r] for r in rows]; w = [max(len(r[i]) for r in [head] + rows) for i in range(len(head))]
    print("\n" + title); line = lambda r: "  " + "  ".join(c.ljust(w[i]) if i == 0 else c.rjust(w[i]) for i, c in enumerate(r))
    print(line(head)); print("  " + "  ".join("-" * x for x in w)); [print(line(r)) for r in rows]
    if note: print("  " + note)


def past_ranks():
    """Preseason consensus position ranks: the last set published before each season opened. {year: {nfl id: rank}}"""
    import pandas as pd
    box = os.environ.get("FF_ARCHIVE")
    if box:
        ecr = pd.read_parquet(Path(box) / "db_fpecr.parquet", columns=["id", "pos", "ecr", "ecr_type", "page_type", "scrape_date"]); ids = pd.read_csv(Path(box) / "db_playerids.csv", low_memory=False)
    else:
        import nflreadpy as nfl
        ecr = nfl.load_ff_rankings("all").to_pandas(); ids = nfl.load_ff_playerids().to_pandas()
    link = {str(int(float(a))): b for a, b in zip(ids.fantasypros_id, ids.gsis_id) if pd.notna(a) and pd.notna(b)}
    ecr["d"] = ecr.scrape_date.astype(str); ecr = ecr[(ecr.ecr_type == "ro") & (ecr.page_type == "redraft-overall") & ecr.pos.isin(POS)]
    out = {}
    for y in YEARS:
        x = ecr[(ecr.d >= f"{y}-08-15") & (ecr.d <= f"{y}-09-04")]
        if x.empty: continue
        x = x[x.d == x.d.max()].sort_values("ecr").drop_duplicates("id"); x = x.assign(rank=x.groupby("pos").cumcount() + 1)
        out[y] = {link[str(int(float(i)))]: int(r) for i, r in zip(x.id, x["rank"]) if str(int(float(i))) in link}
    return out


def backtest():
    """Every season is graded with only what was known the summer before. The projection step is refitted each time on earlier seasons."""
    import pandas as pd
    from dynasty import backtest as B, config as C, engine as E
    from dynasty.data import load, snapshot
    ecr = past_ranks(); raw = load(range(2012, 2027)); snaps = {y: snapshot(raw, y) for y in range(2014, 2026)}; who = raw["people"]; rows = []
    for y in YEARS:
        if y not in ecr: continue
        fit = B.fit(snaps, range(2014, y), y - 1); q = {p["key"]: p for p in snaps[y - 1]}
        val, _ = E.value_all(snaps[y - 1], C.LEAGUE, y - 1, fit)
        for v in val:
            real, last = raw["seasons"].get(v["key"], {}).get(y), q[v["key"]]["seasons"].get(y - 1)
            pts = lambda s, sc: E.points(s, sc, v["pos"]) / s["g"] if s and s["g"] >= 6 else None
            half = {**C.PPR, "rec": .5}
            rows.append({"y": y, "id": v["key"], "pos": v["pos"], "cons": ecr[y].get(v["key"]), "grade": v["composite"], "vorp3": v["vorp3"], "year1": v["years"][0]["ppg"],
                         "last": pts(last, C.PPR), "ppr": pts(real, C.PPR), "half": pts(real, half)})
    d = pd.DataFrame(rows); d["cons"] = pd.to_numeric(d["cons"]); g = d.groupby(["y", "pos"])
    M = {"year1": "Year-1 VORP", "grade": "Dynasty Grade", "vorp3": "3-Year VORP", "last": "Redraft math*", "cons": "Consensus"}
    for m in ("year1", "grade", "vorp3", "last"): d["r_" + m] = g[m].rank(ascending=False, method="first")
    d["r_cons"] = d["cons"]
    for s in ("ppr", "half"): d["f_" + s] = g[s].rank(ascending=False, method="first")
    rho = lambda x, m, s: x["r_" + m].rank().corr(x["f_" + s].rank())
    now, T, H, Bt = {"rho": {}, "hit": {}}, {}, [], []
    for s in ("ppr", "half"):
        T[s] = []
        for p in POS:
            # The same players for everyone: ranked by the experts, 6+ games played, and a prior season to go on
            x = d[(d.pos == p) & (d.cons <= DEEP[p]) & d[s].notna()]; vals = {}
            for m in M:
                z = [(rho(k[k["r_" + m].notna() & k["last"].notna()], m, s)) for _, k in x.groupby("y")]; vals[m] = sum(z) / len(z)
            if s == "ppr": now["rho"][p] = {m: round(v, 3) for m, v in vals.items()}
            T[s].append([p, len(x[x["last"].notna()])] + ["%.2f" % vals[m] for m in M])
    for p in POS:
        n, x = TOP[p], d[d.pos == p]; r = [p + " top " + str(n)]
        for m in M:
            k = x[x["r_" + m] <= n]; h = (k["f_ppr"] <= n).sum() / len(k); r.append("%.0f%%" % (100 * h)); now["hit"].setdefault(p, {})[m] = round(float(h), 3)
        H.append(r)
    for m in ("year1", "grade"):
        for p in POS:
            x = d[d.pos == p]; out = x.cons.isna() | (x.cons > 12); mine = x["r_" + m] <= 12; good = x["f_ppr"] <= 12
            up, dn = x[mine & out], x[~mine & (x.cons <= 12)]
            Bt.append([M[m], p, f"{int(good[up.index].sum())} of {len(up)}", "%.0f%%" % (100 * good[up.index].mean()) if len(up) else "-", f"{int((~good[dn.index]).sum())} of {len(dn)}", "%.0f%%" % (100 * (~good[dn.index]).mean()) if len(dn) else "-"])
    yrs = f"{min(ecr)}-{max(ecr)}"
    table(f"SPEARMAN RANK CORRELATION, preseason position rank vs PPG finish, {yrs}, full PPR (1.00 = perfect)", ["", "Players"] + list(M.values()), T["ppr"])
    table("SAME TEST, half PPR finishes", ["", "Players"] + list(M.values()), T["half"], "*Redraft math = the real Redraft formula's order when last season's stats stand in for projections. See the notes.")
    by = [[y, len(ecr[y])] + ["%.2f" % (sum(rho(k[k["last"].notna()], m, "ppr") for _, k in d[(d.y == y) & d.ppr.notna()].pipe(lambda k: k[k.cons <= k.pos.map(DEEP)]).groupby("pos")) / 4) for m in M] for y in ecr]
    table("BY SEASON, average of the four positions, full PPR", ["", "Ranked"] + list(M.values()), by, "2026 is through the last finished week.")
    table(f"HIT RATE, how many preseason picks for the top tier finished there, {yrs}", [""] + list(M.values()), H, "Under 6 games counts as a miss.")
    table("DISAGREEMENTS WITH THE EXPERTS about the top 12", ["Our ranking", "Pos", "We said yes, they said no: right", "", "They said yes, we said no: right", ""], Bt)
    if BASE.exists():
        old = json.loads(BASE.read_text())
        for p in POS:
            for k, room, word in (("rho", .03, "correlation"), ("hit", .05, "hit rate")):
                w = [f"{M[m]} {old[k][p][m]:.2f} to {now[k][p][m]:.2f}" for m in ("year1", "grade", "vorp3") if now[k][p][m] < old[k][p][m] - room]
                check("1. Accuracy", f"{p} {word} has not slipped since the saved floor", not w, "; ".join(w))
    for p in POS: check("1. Accuracy", f"{p}: grade ranks players at least as well as last season's points do (0.03 margin)", now["rho"][p]["grade"] > now["rho"][p]["last"] - .03, "%.2f vs %.2f" % (now["rho"][p]["grade"], now["rho"][p]["last"]))
    return now


def main():
    a = argparse.ArgumentParser(); a.add_argument("--drafts", type=int, default=100); a.add_argument("--save", action="store_true"); o = a.parse_args(); t0 = time.time()
    print("=" * 78 + "\nGRIDIRONOS DRAFT AND VALUATION CHECK\n" + "=" * 78, flush=True)
    app = subprocess.Popen(["node", str(R / "tests/verify-draft-app.js"), str(o.drafts)], stdout=subprocess.PIPE, text=True)
    try:
        now = backtest()
        if o.save or not BASE.exists(): BASE.write_text(json.dumps(now, indent=1) + "\n"); NOTES.append("Saved today's accuracy as the floor for later runs.")
    except (ConnectionError, OSError) as e: check("1. Accuracy", "Historical backtest", None, "NOT RUN: " + str(e).split(":")[0][:90])
    x = app.communicate()[0]
    if app.returncode: check("4. Simulated drafts", "The draft rooms ran", False, "the app half stopped early")
    else:
        d = json.loads(x); [check(c["group"], c["name"], c["ok"], c["detail"]) for c in d["checks"]]; t = d["tables"]
        table("QB REPLACEMENT LINE AND WHERE THE TOP 3 QBs SIT ON A SUPERFLEX BOARD", ["", "Dyn 1-QB", "Dyn SF", "Redraft 1-QB", "Redraft SF", "Dyn SF top QBs at", "Redraft SF top QBs at"], t["scaling"])
        table("ROSTER CONSTRUCTION, coach's picks from early, middle and late slots", ["", "Drafts", "Empty spots", "Usual QB-RB-WR-TE", "Most QB", "Most TE", "1st QB rd", "2nd QB rd", "Rivals' most QB / TE"], t["drafts"])
        table("ROOKIE MODE, does my synced roster change the pick?", ["", "Built weak at", "Coach sees weak", "Best value", "Coach picks", "Best player at that spot moves"], t["rookie"])
        table("CHOP MODE, per drafted starting lineup", ["", "Chop mode off", "Chop mode on"], t["chop"])
    for f in sorted((R / "tests").glob("*.test.js")) + sorted((R / "tests").glob("test_*.py")):
        p = subprocess.run(["node" if f.suffix == ".js" else sys.executable, str(f)], capture_output=True, text=True, cwd=R); check("8. Existing tests", f.name, p.returncode == 0, ((p.stdout.strip() or p.stderr.strip()).splitlines() or [""])[-1][:90])
    print("\n" + "=" * 78 + "\nCHECKS\n" + "=" * 78); last = None
    for g, n, ok, info in sorted(CHECKS, key=lambda c: c[0]):
        if g != last: print("\n" + g); last = g
        print(("  PASS  " if ok else "  ----  " if ok is None else "  FAIL  ") + n + (f"\n          {info}" if info else ""))
    print("\nNOTES\n  - Consensus is the experts' average preseason rank (PPR), the last one published before each season. No true ADP history was available."
          "\n  - Real Redraft accuracy cannot be tested yet: it runs on Sleeper's preseason projections, and past ones were never saved."
          "\n  - The simulated drafts use this season's real stats and a made-up ADP, so read them as stress tests, not forecasts."
          "\n  - The grade's 40/30/5/25 weights were chosen while looking at 2021-23, so 2024-26 are the cleaner seasons.")
    for n in NOTES: print("  - " + n)
    bad = sum(c[2] is False for c in CHECKS); skip = sum(c[2] is None for c in CHECKS)
    print("\n" + "=" * 78 + f"\n{'FAILED' if bad else 'PASSED'}: {sum(c[2] is True for c in CHECKS)} passed, {bad} failed" + (f", {skip} not run" if skip else "") + f"  ({(time.time() - t0) / 60:.1f} min)\n" + "=" * 78)
    sys.exit(1 if bad else 0)


if __name__ == "__main__": main()
