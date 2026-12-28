"""Team diagnosis and trade finder for one synced league.

league = {"teams": [{"id", "name", "mine"}], "players": [{"key", "team"}], "picks": [{"season", "round", "owner"}] or None}
That is the shape the app saves for Sleeper and ESPN leagues, so both work the same way.
"""
from itertools import combinations
from statistics import mean, pstdev

from . import config as C, engine as E, trade as T



def now_ppg(q, lg, sc, now):
    """Realistic points per game this season: real points, usage points and last year. Out or on IR = 0."""
    r, w = q["seasons"].get(now), C.NOW
    if q.get("out") or not r or not r["g"]: return 0.0
    a, x = E.points(r, lg["scoring"], q["pos"]) / r["g"], E.points(r["exp"], lg["scoring"], q["pos"]) / r["g"]
    p = q["seasons"].get(now - 1)
    last = E.points(p, lg["scoring"], q["pos"]) / p["g"] if p and p["g"] else a
    v, k = w["actual"] * a + w["expected"] * x + w["last_year"] * last, w["steady_games"]
    return max(0.0, (v * r["g"] + sc[q["pos"]]["replacement"] * k) / (r["g"] + k))      # one big game isn't a season


def best_lineup(roster, starters):
    """Highest scoring legal lineup right now."""
    left, out = sorted(roster, key=lambda r: (-r["now"], r["key"])), []
    for slot in T.ORDER:
        for _ in range(int(starters.get(slot, 0))):
            r = next((r for r in left if r["pos"] in T.SLOT_POS[slot].split()), None)
            if r: out.append(r); left.remove(r)
    return out


def total(rows, k): return sum(r[k] for r in rows)


def core_size(lg):
    """How many players at a position a team really leans on: its share of the starting lineup, rounded."""
    need = E.demand(lg)
    return {p: max(1, int(need[p]["start"] / lg["teams"] + .5)) if need[p]["start"] else 0 for p in C.POS}


def core_grade(roster, pos, n):
    """Average grade of the top n at a position. An empty spot counts as 40."""
    g = sorted((r["grade"] for r in roster if r["pos"] == pos), reverse=True)[:n]
    return sum(g + [40.0] * (n - len(g))) / n if n else 0.0


def z(v, all_):
    s = pstdev(all_)
    return (v - mean(all_)) / s if s > 1e-9 else 0.0


def diagnose(league, players, lg, now, fit):
    rows, sc = E.value_all(players, lg, now, fit); src = {q["key"]: q for q in players}; by = {}
    for r in rows: r["now"] = now_ppg(src[r["key"]], lg, sc, now); r["out"] = bool(src[r["key"]].get("out")); by[r["key"]] = r
    table = E.pick_table(fit["classes"], players, lg, now, fit) if league.get("picks") else []
    size, teams = core_size(lg), []
    for t in league["teams"]:
        ro = [by[p["key"]] for p in league["players"] if p["team"] == t["id"] and p["key"] in by]
        line = best_lineup(ro, lg["starters"])
        pk = sum(E.pick_value(table, lg["teams"], k["round"], None, max(0, k["season"] - now - 1)) for k in league.get("picks") or [] if k["owner"] == t["id"])
        teams.append({"id": t["id"], "name": t["name"], "mine": bool(t.get("mine")), "roster": ro, "lineup": [r["key"] for r in line],
                      "now": total(line, "now"), "vorp3": total(ro, "vorp3") + pk, "picks": pk,
                      "grades": {p: core_grade(ro, p, size[p]) for p in C.POS}})
    for p in C.POS:
        avg = mean(t["grades"][p] for t in teams)
        for t in teams: t.setdefault("diff", {})[p] = t["grades"][p] - avg
        spare = [sum(sorted((r["vorp3"] for r in t["roster"] if r["pos"] == p), reverse=True)[size[p]:]) for t in teams]
        for t, s in zip(teams, spare): t.setdefault("depth", {})[p] = s - mean(spare)
    N, V = [t["now"] for t in teams], [t["vorp3"] for t in teams]
    for t in teams:
        t["now_z"], t["future_z"] = z(t["now"], N), z(t["vorp3"], V)
        t["now_rank"], t["future_rank"] = 1 + sum(x > t["now"] for x in N), 1 + sum(x > t["vorp3"] for x in V)
        t["class"] = next(n for lo, n in C.CLASSES if t["now_z"] >= lo); t["lean"] = t["now_z"] - t["future_z"]
        t["timeline"] = timeline(t)
        t["strong"] = [p for p in C.POS if size[p] and (t["diff"][p] >= C.NEED_GAP or t["depth"][p] >= C.DEPTH_GAP and t["diff"][p] > -C.NEED_GAP)]; t["weak"] = [p for p in C.POS if size[p] and t["diff"][p] <= -C.NEED_GAP]
    return {"teams": teams, "core": size, "league_now": mean(N), "league_vorp3": mean(V), "spot": T.spot_cost(rows, lg), "lg": lg}


def timeline(t):
    """Title teams play for now and rebuilds play for later. In between, it depends which half is ahead."""
    if t["class"] == C.CLASSES[0][1]: return "Win-now"
    if t["class"] == C.CLASSES[-1][1] or t["lean"] <= -C.TIMELINE_GAP: return "Building"
    return "Win-now" if t["class"] == C.CLASSES[1][1] or t["lean"] >= C.TIMELINE_GAP else "Balanced"


SIDE = {"Building": 0, "Balanced": 1, "Win-now": 2}


def contender(me, them):
    """Of two teams, the one further along the win-now side."""
    return (SIDE[me["timeline"]], me["now"]) >= (SIDE[them["timeline"]], them["now"])


def swap(roster, out, inn): return [r for r in roster if r["key"] not in {o["key"] for o in out}] + inn


def judge(D, me, them, give, get):
    """Both sides must gain what they are playing for, at a price the trade checker calls fair."""
    lg = D["lg"]; best_out, best_in = max(give, key=lambda r: r["vorp3"]), max(get, key=lambda r: r["vorp3"])
    if min(best_out["vorp3"], best_in["vorp3"]) < C.CENTERPIECE * max(best_out["vorp3"], best_in["vorp3"]): return None
    a, b = total(give, "vorp3"), total(get, "vorp3")
    if abs(a - b) > 2 * C.VALUE_GAP * max(a, b): return None          # quick skip before the full math
    res = T.evaluate(give, get, lg, D["spot"], me["roster"], them["roster"])
    if res["verdict"] != "Fair": return None
    def side(t, out, inn):
        after = swap(t["roster"], out, inn)
        pts = total(best_lineup(after, lg["starters"]), "now") - t["now"]
        fix = sum(max(0.0, core_grade(after, p, D["core"][p]) - t["grades"][p]) for p in C.POS if D["core"][p] and t["diff"][p] < 0)
        hurt = min(t["diff"][p] + min(0.0, core_grade(after, p, D["core"][p]) - t["grades"][p]) for p in C.POS if D["core"][p])
        worse = any(core_grade(after, p, D["core"][p]) < t["grades"][p] - .5 for p in t["weak"])
        return pts, fix, -99 if worse else hurt                       # never make a weak spot weaker
    mp, mf, mh = side(me, give, get); tp, tf, th = side(them, get, give)
    mv, tv = res["b_sends"] - res["a_sends"] - res["a_spot_penalty"], res["a_sends"] - res["b_sends"] - res["b_spot_penalty"]
    if abs(mv - tv) / 2 > C.VALUE_GAP * max(res["a_sends"], res["b_sends"]): return None
    if len(give) != len(get):                                         # quantity for quality costs a little extra
        star_mine = best_out["vorp3"] >= best_in["vorp3"]
        if (mv if star_mine else tv) < C.STAR_TAX * max(best_out["vorp3"], best_in["vorp3"]): return None
    first = contender(me, them)
    win, build = ((mp, mv), (tp, max(tv, res["b_lineup"]))) if first else ((tp, tv), (mp, max(mv, res["a_lineup"])))
    if win[0] < .5 or build[1] <= 0: return None                      # contender scores more now, builder gains value or a better 3-year lineup
    if min(res["a_lineup"], res["b_lineup"]) < C.LINEUP_FLOOR: return None      # nobody guts the next three years
    if min(mh, th) < -12: return None                                 # nobody opens a crater
    if mf <= 0 or tf <= 0: return None                                # each side gets better where it is below average
    score = min(win[0], 4) / 4 + min(build[1], 60) / 60 + min(mf, 12) / 12 + min(tf, 12) / 12 - 2 * res["gap"] - 4 * abs(mv - tv) / 2 / max(res["a_sends"], res["b_sends"]) - .15 * (len(give) + len(get) - 2)
    return {"give": [r["key"] for r in give], "get": [r["key"] for r in get], "team": them["id"], "score": score, "gap": res["gap"],
            "a_sends": res["a_sends"], "b_sends": res["b_sends"], "my_spot": res["a_spot_penalty"], "their_spot": res["b_spot_penalty"],
            "my_now": mp, "their_now": tp, "my_value": mv, "their_value": tv, "my_lineup3": res["a_lineup"], "their_lineup3": res["b_lineup"], "my_fix": mf, "their_fix": tf, "i_contend": first,
            "opposite": abs(SIDE[me["timeline"]] - SIDE[them["timeline"]])}


def packages(roster, need):
    """One or two players. The lead piece plays a spot the other side needs."""
    pool = sorted((r for r in roster if r["vorp3"] >= C.MIN_VORP and r["grade"] >= C.MIN_GRADE), key=lambda r: (-r["vorp3"], r["key"]))[:14]
    out = [(r,) for r in pool if r["pos"] in need]
    return out + [c for c in combinations(pool, 2) if c[0]["pos"] in need or c[1]["pos"] in need]


def find_trades(D, n=3):
    """Best fair swaps with other rosters: my surplus for their need, opposite timelines first."""
    me = next(t for t in D["teams"] if t["mine"]); found = []
    rank = lambda t: sorted((p for p in C.POS if D["core"][p]), key=lambda p: t["diff"][p])
    my_need = [p for p in rank(me) if me["diff"][p] < 0] or rank(me)[:1]
    my_extra = me["strong"] or rank(me)[-1:]
    for them in D["teams"]:
        if them["mine"] or not them["roster"]: continue
        want = [p for p in my_extra if them["diff"][p] < 0]     # my surplus, their soft spot
        if not want: continue
        gets = packages(them["roster"], my_need)
        for give in packages(me["roster"], want):
            for get in gets:
                j = judge(D, me, them, list(give), list(get))
                if j: found.append(j)
    found.sort(key=lambda j: (-j["opposite"], -j["score"], j["give"], j["get"]))
    out = []
    for relax in (0, 1):                                             # different partners first, then different players
        for j in found:
            if len(out) == n: break
            if j in out: continue
            if any(j["team"] == o["team"] for o in out) and not relax: continue
            if any(set(j["get"]) & set(o["get"]) or j["give"] == o["give"] for o in out): continue
            out.append(j)
    return out
