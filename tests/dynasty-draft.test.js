/* Dynasty Draft scoring on top of the shared grades. Run: node tests/dynasty-draft.test.js */
global.window = {};
const A = require("assert"), fs = require("fs"), path = require("path"), R = path.join(__dirname, "..");
["dynasty-value", "dynasty-draft"].forEach(f => require(path.join(R, "js", f + ".js")));
const e = window.DynastyValue.open(JSON.parse(fs.readFileSync(path.join(R, "data/dynasty_values.json")))), D = window.DynastyDraft;
const PPR = { pass_yd: .04, pass_td: 4, int: -2, rush_yd: .1, rush_td: 6, rec: 1, rec_yd: .1, rec_td: 6, fum_lost: -2 };
const lg = (teams, sf, te) => ({ teams, starters: { QB: 1, RB: 2, WR: 2, TE: 1, FLEX: 2, WRRB: 0, REC: 0, SUPER_FLEX: sf }, bench: 14, scoring: { ...PPR, te_rec_bonus: te } });
const V = e.valueLeague(lg(12, 1, 0)), top = 500, row = (pos, age, capital) => ({ pos, age, grade: 85, vorp3: 300, years: [{ vorp: 110 }, { vorp: 100 }, { vorp: 90 }], parts: { capital: capital || 0 } });
const keep = (pos, age, s) => D.strategyScore(row(pos, age), top, s) / D.strategyScore(row(pos, age), top, "none");
let n = 0; const t = (name, f) => { f(); n++; console.log("ok  " + name); };
t("the row handed back is the shared engine's own record", () => {
  const r = V.rows[5], x = D.score(V, [{ id: "a", key: r.key, adp: 10 }], "win_now").a; A.strictEqual(x.row, V.byKey[r.key]);
});
t("league size, superflex and TE premium change the replacement line", () => {
  A.ok(e.demand(lg(8, 1, 0)).QB.waiver < e.demand(lg(12, 1, 0)).QB.waiver); A.ok(e.demand(lg(12, 0, 0)).QB.waiver < e.demand(lg(12, 1, 0)).QB.waiver);
  const te = b => e.demand(lg(12, 0, b)).TE.start / 12; A.ok(Math.abs(te(0) - 1.2) < 1e-9 && Math.abs(te(.5) - 1.4) < 1e-9 && Math.abs(te(1) - 1.5) < 1e-9);
  const all = b => { const d = e.demand(lg(12, 0, b)); return d.QB.start + d.RB.start + d.WR.start + d.TE.start; }; A.ok(Math.abs(all(0) - all(1)) < 1e-9);
});
t("win-now is 60% next year, 40% long term", () => {
  const long = .85 * 300 + .15 * 45 / 59 * top; A.ok(Math.abs(D.strategyScore(row("WR", 26), top, "win_now") - (.6 * 330 + .4 * long)) < 1e-6);
});
t("productive struggle boosts only the young, by position", () => {
  [["RB", 24], ["WR", 25], ["TE", 25], ["QB", 27]].forEach(([p, a]) => { A.ok(keep(p, a - .1, "productive_struggle") > 1.05); A.strictEqual(keep(p, a, "productive_struggle"), 1); });
  A.ok(D.strategyScore(row("WR", 22, 100), top, "productive_struggle") > D.strategyScore(row("WR", 22, 0), top, "productive_struggle"));
});
t("rebuild ages running backs hardest and leaves quarterbacks alone until 34", () => {
  A.strictEqual(keep("QB", 33.9, "rebuild"), 1); A.strictEqual(keep("RB", 26.9, "rebuild"), 1); A.strictEqual(keep("WR", 28.9, "rebuild"), 1);
  A.ok(keep("RB", 30, "rebuild") < .35); A.ok(keep("WR", 30, "rebuild") > .7); A.ok(keep("QB", 35, "rebuild") > .7);
});
t("rebuild mixes in 18% market price, others do not", () => {
  const k = V.rows.slice().sort((a, b) => b.vorp3 - a.vorp3)[60].key, s = (adp, st) => D.score(V, [{ id: "a", key: k, adp }], st).a.val;
  A.ok(s(1, "rebuild") > s(150, "rebuild")); A.strictEqual(s(1, "win_now"), s(150, "win_now")); A.ok(D.TUNE.adpShare >= .15 && D.TUNE.adpShare <= .2);
});
t("a player with no grade gets the market price and is marked", () => {
  const x = D.score(V, [{ id: "a", key: null, adp: 20 }, { id: "b", key: null, adp: 999 }], "win_now"); A.ok(x.a.est && !x.a.row && x.a.val > x.b.val && x.b.val === 0);
});
console.log(n + " of 7 passed");
