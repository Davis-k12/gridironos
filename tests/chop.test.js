/* Chop math: draft adjustments, survival odds and FAAB bids. Run: node tests/chop.test.js */
global.window = {};
const A = require("assert"), path = require("path"), fs = require("fs"), R = path.join(__dirname, "..");
require(path.join(R, "js/chop.js"));
const C = window.ChopTools; let n = 0; const t = (name, f) => { f(); n++; console.log("ok  " + name); };
const P = o => Object.assign({ pos: "WR", pts: 238, val: 50, bye: 11, status: "", vol: 0 }, o), ctx = o => Object.assign({ byes: {}, puntWeek: 0, line: 170 }, o), v = (o, c) => C.draftAdjust(P(o), ctx(c)).val;
t("a healthy, average player with a late bye is not changed", () => A.strictEqual(v({}), 50));
t("steady players gain and boom-or-bust players lose, evenly", () => { A.ok(v({ vol: .06 }) < 50 && v({ vol: -.06 }) > 50); A.ok(Math.abs(v({ vol: .06 }) + v({ vol: -.06 }) - 100) < .11); });
t("byes in Weeks 4-6 cost points, Week 7 does not", () => { A.ok(v({ bye: 5 }) < 47 && v({ bye: 6 }) < 47); A.strictEqual(v({ bye: 7 }), 50); });
t("stacking early byes costs more each time, unless that is the punt week", () => {
  A.ok(v({ bye: 5 }, { byes: { 5: 2 } }) < v({ bye: 5 }, { byes: { 5: 1 } })); A.strictEqual(v({ bye: 8 }, { byes: { 8: 2 }, puntWeek: 8 }), 50); A.strictEqual(v({ bye: 13 }, { byes: { 13: 3 } }), 50);
});
t("injury tags get steeper", () => { const s = ["", "Questionable", "Doubtful", "Out", "IR"].map(x => v({ status: x })); for (let i = 1; i < s.length; i++) A.ok(s[i] < s[i - 1]); });
t("bench picks: hurt stashes and unusable players drop", () => {
  const b = (o, c) => C.draftAdjust(P(o), ctx(c)).bench; A.strictEqual(b({}), 1); A.strictEqual(b({ status: "IR" }), .25); A.strictEqual(b({ pts: 120 }), .6); A.strictEqual(b({ status: "Questionable" }), 1);
});
t("cut odds: even teams split evenly, weaker teams risk more, odds add to 1", () => {
  const T = m => ({ mean: m, sd: 22 }), l = [90, 105, 110, 118, 120, 131].map(T); A.ok(Math.abs(C.lowest(T(120), Array(9).fill(T(120))) - .1) < .001);
  const p = l.map((x, i) => C.lowest(x, l.filter((_, j) => j !== i))); A.ok(Math.abs(p.reduce((a, b) => a + b) - 1) < .002); for (let i = 1; i < p.length; i++) A.ok(p[i] < p[i - 1]);
});
t("bottom three is danger, a strong lead is safe", () => {
  const O = Array(9).fill({ mean: 120, sd: 20 }); A.strictEqual(C.standing({ mean: 100, sd: 20 }, O).mood, "danger"); A.strictEqual(C.standing({ mean: 150, sd: 20 }, O).mood, "safe"); A.notStrictEqual(C.standing({ mean: 160, sd: 20 }, O.slice(0, 2)).mood, "danger");
  A.strictEqual(C.standing({ mean: 115, sd: 20 }, [130, 125, 122, 119, 118, 117, 100, 100, 100].map(mean => ({ mean, sd: 20 }))).mood, "even");
});
t("four bids climb, land in their win ranges, and danger bids more", () => {
  const rivals = [610, 380, 460, 225, 310, 160, 410, 90], ends = [[.14, .27], [.44, .57], [.69, .83]], by = {};
  for (const e of [-3, 0, 2, 5, 9]) { for (const m of ["safe", "even", "danger"]) {
    const l = by[m] = C.bidTiers(rivals, 700, e, m, false).list; for (let i = 1; i < 4; i++) A.ok(l[i].bid > l[i - 1].bid);
    ends.forEach((r, i) => A.ok(l[i].win >= r[0] && l[i].win <= r[1], e + m + i + " " + l[i].win)); A.strictEqual(l[3].bid, 611); A.strictEqual(l[3].win, .99);
  } for (let i = 0; i < 3; i++) A.ok(by.safe[i].bid < by.even[i].bid && by.even[i].bid < by.danger[i].bid); }
  A.deepStrictEqual(["safe", "even", "danger"].map(m => C.bidTiers(rivals, 700, 5, m, false).pick), [0, 1, 2]); A.strictEqual(C.bidTiers(rivals, 700, 5, "danger", true).pick, 3);
});
t("a small budget never bids more than it has, and says so honestly", () => { const l = C.bidTiers([500, 400, 300], 40, 5, "danger").list; A.ok(l.every(x => x.bid <= 40)); A.ok(l[3].win < .3); });
t("no hard-coded player tags are left", () => { const h = fs.readFileSync(path.join(R, "index.html"), "utf8"); A.ok(!/fpoe: -?\d|CUT_RISK|INSULATED/.test(h)); });
console.log(n + " of 11 passed");
