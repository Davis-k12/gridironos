// Run: node tests/draft-coach.test.js
const A = require("assert"); global.window = {}; require("../js/draft-coach.js"); const C = window.DraftCoach;
const f = (o, x) => Object.assign({ type: "redraft", teams: 12, slots: Object.assign({ QB: 1, RB: 2, WR: 2, TE: 1, FLEX: 2, SFLEX: 0 }, o) }, x);
const p = (pos, val, adp) => ({ id: pos + val + adp, pos, val, adp }); let n = 0; const t = (m, g) => { g(); n++; };
const top = (l, r, F, k) => C.rank(l, r, F || f(), "redraft", k || 60)[0].x;
t("open starter beats a slightly better player at a full spot", () => A.equal(top([p("RB", 60, 60), p("WR", 45, 60)], ["RB", "RB", "RB", "RB"]).pos, "WR"));
t("second QB sinks in 1-QB leagues, not in superflex", () => { const l = [p("QB", 60, 60), p("RB", 30, 60)]; A.equal(top(l, ["QB"]).pos, "RB"); A.equal(top(l, ["QB"], f({ SFLEX: 1 })).pos, "QB"); });
t("superflex, any size: a QB is due by Round 2 and a second by Round 5, never in 1-QB", () => {
  for (const teams of [8, 10, 12, 14]) for (const mode of ["redraft", "dynasty"]) { const F = s => f({ SFLEX: s }, { teams, type: mode }), go = (l, r, s) => C.rank(l, r, F(s), mode, 20)[0].x.pos, l = [p("RB", 100, 20), p("QB", 60, 20)];
    A.equal(go(l, ["WR"], 1), "QB"); A.equal(go(l, ["QB", "WR", "RB", "TE"], 1), "QB"); A.equal(go(l, ["WR"], 0), "RB"); A.equal(go(l, ["QB", "WR", "RB", "TE"], 0), "RB"); }
});
t("no third TE, even when every one left has the best VORP", () => A.notEqual(top([p("TE", -2, 120), p("WR", -40, 190), p("RB", -45, 200)], ["TE", "TE", "RB", "RB", "WR", "WR"], f(), 130).pos, "TE"));
t("last picks must fill empty spots", () => { const r = "RB RB RB RB WR WR WR WR WR TE TE RB RB".split(" "); A.equal(top([p("RB", 80, 5), p("QB", -60, 250)], r, f({}, { bench: 6 })).pos, "QB"); });
t("below replacement, a falling player beats a deep one", () => A.equal(top([p("RB", -28, 60), p("RB", -25, 220)], ["RB"], f(), 100).adp, 60));
t("scores never go negative and cross zero smoothly", () => { const s = v => C.rank([p("RB", v, 100)], [], f(), "redraft", 100)[0].score; A.ok(s(-200) > 0 && Math.abs(s(0.01) - s(-0.01)) < 0.1 && s(5) > s(-5)); });
t("narrow flex spots are respected", () => A.equal(C.outlook(["RB", "RB", "RB"], f({ FLEX: 1 }, { flexPos: [["WR", "TE"]] }), "redraft").by.RB.fills, null));
t("opponents weigh ADP, need and luck, and vary", () => {
  const l = []; for (let i = 1; i <= 40; i++) l.push(p(["RB", "WR", "QB", "TE"][i % 4], 50, i)); const got = {};
  for (let i = 0; i < 300; i++) { const x = C.opponentPick(l, ["QB"], f(), "redraft", 60); got[x.adp] = 1; A.ok(x.adp < 12); } A.ok(Object.keys(got).length > 2);
  A.ok(Math.abs(C.TUNE.opponent.adp + C.TUNE.opponent.need + C.TUNE.opponent.luck - 1) < 1e-9);
});
t("opponents skip positions they are full at", () => { for (let i = 0; i < 50; i++) A.equal(C.opponentPick([p("QB", 9, 1), p("RB", 9, 9)], ["QB", "QB"], f(), "redraft", 50).pos, "RB"); });
console.log(n + " of 10 passed");
