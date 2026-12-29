"""Dynasty Grade and 3-Year VORP. Pure functions: numbers in, numbers out."""
import math
from . import config as C

# Stat names match the app's scoring settings, so a league's own scoring drops straight in.
STATS = ["pass_yd", "pass_td", "int", "pass_fd", "pass_2pt", "cmp", "rush_yd", "rush_td", "rush_fd", "rush_2pt",
         "rec", "rec_yd", "rec_td", "rec_fd", "rec_2pt", "fum_lost"]


def points(line, scoring, pos):
    """Total fantasy points for a stat line under one league's scoring."""
    s = scoring
    t = sum((line.get(k) or 0) * (s.get(k) or 0) for k in STATS)
    t += (line.get("cmp") or 0) / 5 * (s.get("comp_5") or 0)
    if pos == "TE":
        t += (line.get("rec") or 0) * (s.get("te_rec_bonus") or 0) + (line.get("rec_fd") or 0) * (s.get("te_fd_bonus") or 0)
    return t


def age_curve(pos, age):
    """1.0 at peak, sliding gently on both sides. No cliffs."""
    lo, hi, up, down = C.AGE[pos]
    v = 1 - up * max(0, lo - age) - down * max(0, age - hi)
    return max(C.AGE_FLOOR, v)


def draft_score(pick):
    """0-100. Pick 1 = 100, 32 = 60, 100 = 27, undrafted = 3."""
    return 100 * math.exp(-(pick - 1) / 60) if pick and pick < 260 else 3.0


def flex_mix(scoring):
    """Who fills the flex spots in this league. TE premium scoring moves some of the share to tight ends."""
    s, steps = scoring or {}, C.FLEX_TE_PREMIUM
    x = min(max((s.get("te_rec_bonus") or 0) + (s.get("te_fd_bonus") or 0) / 2, 0), steps[-1][0])
    extra = next(a + (b - a) * (x - x0) / (x1 - x0) for (x0, a), (x1, b) in zip(steps, steps[1:]) if x <= x1) - steps[0][1]
    out = {}
    for slot, mix in C.FLEX_MIX.items():
        te = mix.get("TE", 0)
        add = extra if te and slot != "SUPER_FLEX" else 0
        out[slot] = {p: v + add if p == "TE" else v * (1 - te - add) / (1 - te) for p, v in mix.items()}
    return out


def demand(lg):
    """How many players at each position the league starts, and how many it keeps off waivers."""
    st = {p: float(lg["starters"].get(p, 0)) for p in C.POS}
    for slot, mix in flex_mix(lg.get("scoring")).items():
        for p, s in mix.items():
            st[p] += lg["starters"].get(slot, 0) * s
    t, total = lg["teams"], sum(st.values())
    # bench spots are split the way the lineup is (superflex leagues stash more QBs, and so on)
    out = {p: {"start": t * st[p], "roster": t * st[p] * (1 + lg["bench"] * C.BENCH_HELD / total)} for p in C.POS}
    two_qb = lg["starters"].get("SUPER_FLEX", 0) or lg["starters"].get("QB", 0) > 1
    for p in C.POS:                                          # waiver = the rank where the replacement player sits
        held = C.SUPERFLEX_QB_HELD if p == "QB" and two_qb else C.BENCH_HELD
        out[p]["waiver"] = t * st[p] * (1 + lg["bench"] * held / total)
    return out


def _at(vals, rank):
    """Value at a (fractional) rank, 1 = best."""
    if not vals: return 0.0
    r = min(max(rank, 1), len(vals)) - 1
    i = int(r); j = min(i + 1, len(vals) - 1)
    return vals[i] + (vals[j] - vals[i]) * (r - i)


def scale(players, lg, seasons):
    """What 100 looks like, and the waiver line, at each position in THIS league's scoring."""
    out, need = {}, demand(lg)
    for p in C.POS:
        top = {"ppg": [], "xppg": [], "share": []}; rep = []
        for s in seasons:
            rows = [q["seasons"][s] for q in players if q["pos"] == p and s in q["seasons"] and q["seasons"][s]["g"] >= 6]
            if not rows: continue
            v = sorted((points(r, lg["scoring"], p) / r["g"] for r in rows), reverse=True)
            x = sorted((points(r["exp"], lg["scoring"], p) / r["g"] for r in rows), reverse=True)
            h = sorted((r["share"] for r in rows), reverse=True)
            top["ppg"].append(sum(v[:3]) / 3); top["xppg"].append(sum(x[:3]) / 3); top["share"].append(sum(h[:3]) / 3)
            rep.append(_at(v, need[p]["waiver"] + 1))
        out[p] = {k: sum(a) / len(a) for k, a in top.items()} | {"replacement": sum(rep) / len(rep)}
    return out


def _pct(x): return max(0.0, min(100.0, x))


def components(q, sc, lg, now, fit):
    """The four 0-100 scores behind a player."""
    p, k = q["pos"], sc[q["pos"]]
    prior = _pct(fit["prior"][p][0] + fit["prior"][p][1] * draft_score(q["pick"]))
    dur = [0.0, 0.0]
    num = {"ppg": 0, "xp": 0, "snap": 0, "share": 0}; den = games = 0
    for i, w in enumerate(C.SEASON_WEIGHTS):
        r = q["seasons"].get(now - i)
        if q["draft_year"] and now - i >= q["draft_year"]: dur[0] += w * min(1, (r["g"] if r else 0) / 16); dur[1] += w
        if not r or not r["g"]: continue
        ww = w * r["g"]; den += ww; games += r["g"]
        num["ppg"] += ww * points(r, lg["scoring"], p) / r["g"]
        num["xp"] += ww * points(r["exp"], lg["scoring"], p) / r["g"]
        num["snap"] += ww * r["snap"]; num["share"] += ww * r["share"]
    trust = games / (games + C.PRIOR_GAMES)
    if den:
        prod = _pct(100 * num["ppg"] / den / k["ppg"])
        o = C.OPP_WEIGHTS
        opp = (o["expected_points"] * _pct(100 * num["xp"] / den / k["xppg"]) + o["snap_share"] * _pct(100 * num["snap"] / den / .9)
               + o["team_share"] * _pct(100 * num["share"] / den / k["share"]))
        lost = C.DURABILITY * (1 - (dur[0] / dur[1] if dur[1] else 1))
        y = C.YOUNG_QB
        if p == "QB" and q["age"] < y["under_age"] and q["pick"] and q["pick"] <= y["max_pick"]: lost = min(lost, y["most_lost"])
        prod *= 1 - lost
    else: prod = opp = 0
    done = max(0, now - q["draft_year"] + 1) if q["draft_year"] else 9
    keep = C.DRAFT_FADE[min(done, len(C.DRAFT_FADE) - 1)]
    con = _pct(q["cap"] * (C.CONTRACT_BASE + C.CONTRACT_SECURITY * min(1, max(0, q["years_left"]) / 3)))
    if q.get("rookie_deal") and done >= 2: con = max(con, C.EARNED * opp)
    return {"production": trust * prod + (1 - trust) * prior, "opportunity": trust * opp + (1 - trust) * prior,
            "capital": keep * draft_score(q["pick"]) + (1 - keep) * con,
            "age": 100 * sum(age_curve(p, q["age"] + y) for y in (1, 2, 3)) / 3}


def composite(c): return sum(C.WEIGHTS[k] * c[k] for k in C.WEIGHTS)


def expected_above(mu, line, sd):
    """Average points above the waiver line when the true answer is uncertain by sd."""
    z = (mu - line) / sd
    return (mu - line) * .5 * (1 + math.erf(z / math.sqrt(2))) + sd * math.exp(-z * z / 2) / math.sqrt(2 * math.pi)


def project(pos, comp, age, sc, fit, spread=1.0):
    """Season by season: projected PPG -> points above waivers x games."""
    k, out = sc[pos], []
    for y, f in enumerate(fit["years"][pos], 1):
        mu = k["ppg"] * (f["a"] + f["b"] * comp / 100)
        if fit.get("age_ratio"): mu *= age_curve(pos, age + y) / age_curve(pos, age)
        g = max(0.0, min(16.0, f["g0"] + f["g1"] * comp))
        out.append({"ppg": mu, "games": g, "vorp": g * expected_above(mu, k["replacement"], f["sd"] * k["ppg"] * spread)})
    return out


def grade(comp, cuts):
    """Composite -> Madden-style grade. cuts = composite scores where each band starts."""
    pts = [(0, 40)] + cuts + [(max(100, cuts[-1][0] + 1), 99)]
    for (x0, g0), (x1, g1) in zip(pts, pts[1:]):
        if comp <= x1: return g0 + (g1 - g0) * (comp - x0) / max(1e-9, x1 - x0)
    return 99.0


def label(g): return next(n for lo, n in C.BANDS if g >= lo)


def cuts_for(comps, need):
    """Where the bands start: set by how many players this league actually starts and rosters."""
    v = sorted(comps, reverse=True)
    ranks = [(65, need["roster"]), (75, need["start"] * 1.15), (85, need["start"] * .65), (95, need["start"] / 6)]
    out = []
    for g, r in ranks:
        x = _at(v, r)
        if out and x <= out[-1][0]: x = out[-1][0] + .5
        out.append((x, g))
    return out


def value_all(players, lg, now, fit):
    sc, need = scale(players, lg, [now, now - 1, now - 2]), demand(lg)
    rows = []
    for q in players:
        c = components(q, sc, lg, now, fit); m = composite(c)
        yrs = project(q["pos"], m, q["age"], sc, fit)
        rows.append({"key": q["key"], "name": q["name"], "pos": q["pos"], "age": q["age"], "parts": c, "composite": m,
                     "years": yrs, "vorp3": sum(y["vorp"] for y in yrs)})
    for p in C.POS:
        g = [r for r in rows if r["pos"] == p]; cuts = cuts_for([r["composite"] for r in g], need[p])
        for r in g: r["grade"] = grade(r["composite"], cuts); r["label"] = label(r["grade"])
    return rows, sc


def pick_table(classes, players, lg, now, fit, rounds=5):
    """3-year VORP for each rookie pick. Average of real past classes, priced by the same engine."""
    sc = scale(players, lg, [now, now - 1, now - 2]); n = rounds * lg["teams"]; tot = [0.0] * n
    for cl in classes:
        v = []
        for pos, pick, age in cl:
            q = {"pos": pos, "pick": pick, "draft_year": now + 1, "age": age - 1, "cap": 0, "years_left": 0, "seasons": {}}
            v.append(sum(y["vorp"] for y in project(pos, composite(components(q, sc, lg, now, fit)), q["age"], sc, fit, C.ROOKIE_SPREAD)))
        v.sort(reverse=True)
        for i in range(n): tot[i] += (v[i] if i < len(v) else 0) / len(classes)
    return tot


def pick_value(table, teams, rnd, slot=None, years_out=0):
    """slot 1..teams, or None when the finish is unknown (uses the round average)."""
    a = (rnd - 1) * teams
    if a >= len(table): return 0.0
    v = table[a + slot - 1] if slot else sum(table[a:a + teams]) / teams
    return v * C.PICK_DISCOUNT ** years_out
