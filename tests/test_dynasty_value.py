"""The Python engine and the in-app copy must agree, and the rules must hold. Run: python tests/test_dynasty_value.py"""
import json, subprocess, sys, tempfile
from pathlib import Path
R = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(R / "scripts"))
from build_dynasty_values import unpack
from dynasty import config as C, diagnosis as G, engine as E, trade as T

D = json.loads((R / "data/dynasty_values.json").read_text()); P = [unpack(r) for r in D["players"]]; now = D["season"]
LG = [C.LEAGUE,
      {"teams": 8, "starters": {"QB": 1, "RB": 2, "WR": 3, "TE": 1, "FLEX": 1, "SUPER_FLEX": 1}, "bench": 9, "scoring": {**C.PPR, "te_rec_bonus": .5, "rec_fd": .5, "rush_fd": .5}},
      {"teams": 10, "starters": {"QB": 2, "RB": 2, "WR": 2, "TE": 1, "WRRB": 1, "REC": 1}, "bench": 7, "scoring": {**C.PPR, "rec": .5, "pass_td": 6, "comp_5": 1}}]
want = []
for lg in LG:
    rows, _ = E.value_all(P, lg, now, D["fit"]); k = {r["key"]: r for r in rows}; top = sorted(rows, key=lambda r: -r["vorp3"])
    ra, rb = top[0:60:4], top[1:60:4]; sp = T.spot_cost(rows, lg); tab = E.pick_table(D["fit"]["classes"], P, lg, now, D["fit"])
    pk = E.pick_value(tab, lg["teams"], 2, None, 1)
    tr = T.evaluate([ra[0]], [rb[2], rb[5], rb[8]], lg, sp, ra, rb, 0, pk)
    want.append({"v": {r["key"]: [r["grade"], r["vorp3"], r["label"]] for r in rows}, "ra": [r["key"] for r in ra], "rb": [r["key"] for r in rb], "pick": pk, "tr": tr})
f = Path(tempfile.mkdtemp()) / "x.json"; f.write_text(json.dumps({"lg": LG, "want": want}))
js = """global.window={};require(%r);const fs=require('fs'),x=JSON.parse(fs.readFileSync(%r)),e=window.DynastyValue.open(JSON.parse(fs.readFileSync(%r)));
let worst=0,labels=0;const d=(a,b)=>{worst=Math.max(worst,Math.abs(a-b))};
x.lg.forEach((lg,i)=>{const V=e.valueLeague(lg),w=x.want[i];for(const k in w.v){d(V.byKey[k].grade,w.v[k][0]);d(V.byKey[k].vorp3,w.v[k][1]);labels+=V.byKey[k].label!==w.v[k][2]}
const g=l=>l.map(k=>V.byKey[k]),a=g(w.ra),b=g(w.rb),p=e.pickValue(V,e.season+2,2);d(p,w.pick);const t=e.trade(V,[a[0]],[b[2],b[5],b[8]],a,b,0,p);
for(const k in w.tr)typeof w.tr[k]==='number'?d(t[k],w.tr[k]):labels+=t[k]!==w.tr[k]});console.log(JSON.stringify({worst,labels}))""" % (str(R / "js/dynasty-value.js"), str(f), str(R / "data/dynasty_values.json"))
o = json.loads(subprocess.check_output(["node", "-e", js])); assert o["worst"] < .01 and o["labels"] == 0, o

assert abs(sum(C.WEIGHTS.values()) - 1) < 1e-9 and max(C.WEIGHTS.values()) <= .4
for p in C.POS:  # no cliffs: a birthday never costs more than 7 points of the curve
    assert max(E.age_curve(p, a) - E.age_curve(p, a + 1) for a in range(20, 40)) <= .0701
    assert E.age_curve(p, C.AGE[p][0]) == E.age_curve(p, C.AGE[p][1]) == 1
one, _ = E.value_all(P, LG[0], now, D["fit"]); sf, _ = E.value_all(P, {**LG[0], "starters": {**LG[0]["starters"], "SUPER_FLEX": 1}}, now, D["fit"])
tep, _ = E.value_all(P, {**LG[0], "scoring": {**C.PPR, "te_rec_bonus": .5}}, now, D["fit"])
tot = lambda rows, p: sum(sorted((r["vorp3"] for r in rows if r["pos"] == p), reverse=True)[:12])
assert tot(sf, "QB") > 1.2 * tot(one, "QB") and tot(tep, "TE") > 1.05 * tot(one, "TE")
# Team diagnosis: snake-draft made-up leagues, then compare every team and every trade idea
cases, ideas = [], 0
for lg in LG:
    rows, _ = E.value_all(P, lg, now, D["fit"]); pool = sorted(rows, key=lambda r: -r["vorp3"])[:lg["teams"] * 16]; n = lg["teams"]
    L = {"teams": [{"id": str(i), "name": "T%d" % i, "mine": False} for i in range(n)], "players": [{"key": r["key"], "team": str((i * 7 + i // n) % n)} for i, r in enumerate(pool)],
         "picks": [{"season": now + 1 + y, "round": 1, "owner": str(i // 2)} for i in range(n) for y in (0, 1)]}
    for me in range(6):
        for i, t in enumerate(L["teams"]): t["mine"] = i == me
        X = G.diagnose(L, P, lg, now, D["fit"]); tr = G.find_trades(X); ideas += len(tr); by = {t["id"]: t for t in X["teams"]}; M = by[str(me)]
        assert len(tr) <= 3 and len({k for t in X["teams"] for k in [t["class"]]} & {n for _, n in C.CLASSES}) >= 2
        for j in tr:
            assert set(j["give"]) <= {r["key"] for r in M["roster"]} and set(j["get"]) <= {r["key"] for r in by[j["team"]]["roster"]}
            assert j["gap"] <= C.FAIR_GAP and j["my_fix"] > 0 and j["their_fix"] > 0 and (j["my_now"] if j["i_contend"] else j["their_now"]) >= .5
        cases.append({"lg": lg, "L": json.loads(json.dumps(L)), "teams": [[t["now"], t["vorp3"], t["class"], t["timeline"], t["strong"], t["weak"], t["now_rank"], t["future_rank"], [t["grades"][p] for p in C.POS]] for t in X["teams"]],
                      "trades": [[j["team"], j["give"], j["get"], j["my_now"], j["their_now"], j["my_value"], j["their_value"], j["opposite"]] for j in tr]})
f.write_text(json.dumps(cases))
js = """global.window={};require(%r);const fs=require('fs'),x=JSON.parse(fs.readFileSync(%r)),e=window.DynastyValue.open(JSON.parse(fs.readFileSync(%r)));let bad=[];
const eq=(a,b)=>typeof a==='number'?Math.abs(a-b)<.01:Array.isArray(a)?a.length===b.length&&a.every((v,i)=>eq(v,b[i])):a===b;
x.forEach((c,i)=>{const D=e.diagnose(e.valueLeague(c.lg),c.L);D.teams.forEach((t,k)=>{const g=[t.now,t.vorp3,t.class,t.timeline,t.strong,t.weak,t.nowRank,t.futureRank,['QB','RB','WR','TE'].map(p=>t.grades[p])];if(!eq(g,c.teams[k]))bad.push([i,k,g,c.teams[k]])});
const r=e.findTrades(D).map(j=>[j.team,j.give,j.get,j.my_now,j.their_now,j.my_value,j.their_value,j.opposite]);if(!eq(r,c.trades))bad.push([i,r,c.trades])});console.log(JSON.stringify(bad.slice(0,2)))""" % (str(R / "js/dynasty-value.js"), str(f), str(R / "data/dynasty_values.json"))
bad = json.loads(subprocess.check_output(["node", "-e", js])); assert not bad, bad
assert ideas >= 5, ideas

n1, n2 = E.demand(LG[0]), E.demand(LG[1])
assert n1["QB"]["waiver"] == n1["QB"]["roster"] and n2["QB"]["waiver"] > n2["QB"]["roster"] and n2["RB"]["waiver"] == n2["RB"]["roster"]  # superflex QBs only
hurt = {**next(q for q in P if q["name"] == "Jayden Daniels"), "age": 25.0}; sc0 = E.scale(P, LG[0], [now, now - 1, now - 2])
prod = lambda **k: E.components({**hurt, **k}, sc0, LG[0], now, D["fit"])["production"]
assert prod() > prod(age=26.0) + 1 and prod() > prod(pick=33) + 1                       # young first-rounders only
assert all(0 <= r["grade"] <= 99 and r["vorp3"] >= 0 for r in one)
s = {"key": "s", "pos": "WR", "vorp3": 300, "years": [{"vorp": 100}] * 3}; b = [{"key": str(i), "pos": "WR", "vorp3": 100, "years": [{"vorp": 100 / 3}] * 3} for i in range(3)]
t = T.evaluate([s], b, C.LEAGUE, 25); assert t["a_spot_penalty"] == 50 and t["verdict"] == "Fair" and t["edge_a"] < 0
assert T.evaluate([s], b, C.LEAGUE, 60)["verdict"] == "Favors B"
print("dynasty values: all passed (Python and app agree within %.4f across %d players x 3 leagues)" % (o["worst"], len(P)))
