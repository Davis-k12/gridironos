/* Dynasty Draft order. It reads the shared Dynasty Grade and 3-Year VORP (js/dynasty-value.js) and never recalculates them.
   The strategy buttons only change the draft score, which is what the board is sorted by. All the dials are in TUNE. */
(function () {
  "use strict";
  var TUNE = {
    gradeShare: 0.15,                                 // the rest is 3-year VORP
    winNow: { year1: 0.6, long: 0.4 },
    // Productive Struggle: under this age gets a boost that grows with each year under, plus more for a high NFL draft slot
    young: { under: { QB: 27, RB: 24, WR: 25, TE: 25 }, base: 0.10, perYear: 0.05, most: 0.25, capital: 0.15 },
    // Rebuild: from this age on, keep this share of the value for every year past it
    aging: { RB: [27, 0.70], WR: [29, 0.85], TE: [29, 0.85], QB: [34, 0.80] },
    adpShare: 0.18                                    // Rebuild: how much the market price counts
  };
  function desc(a) { return a.slice().sort(function (x, y) { return y - x; }); }

  function strategyScore(r, top, strat) {
    var share = TUNE.gradeShare, g = Math.max(0, r.grade - 40) / 59 * top;
    var long = (1 - share) * r.vorp3 + share * g;
    if (strat === "win_now") return TUNE.winNow.year1 * 3 * r.years[0].vorp + TUNE.winNow.long * long;
    if (strat === "productive_struggle") {
      var y = TUNE.young, under = y.under[r.pos] - r.age;
      return under > 0 ? long * (1 + Math.min(y.most, y.base + y.perYear * under) + y.capital * r.parts.capital / 100) : long;
    }
    if (strat === "rebuild") {
      var a = TUNE.aging[r.pos];
      // Half a year is taken off right at the line, then it slides smoothly
      return r.age >= a[0] ? long * Math.pow(a[1], r.age - a[0] + 0.5) : long;
    }
    return long;
  }
  // The market price of an ADP: what the player ranked there is worth in this league. 0 when nobody is drafting him.
  function market(curve, adp) {
    if (!(adp > 0) || adp >= curve.length) return 0;
    var i = Math.max(0, adp - 1), lo = Math.floor(i), hi = Math.min(lo + 1, curve.length - 1);
    return curve[lo] + (curve[hi] - curve[lo]) * (i - lo);
  }
  /* V: a league from valueLeague(). items: [{ id, key, adp }]. Returns { id: { val, row, est } }.
     row is the shared engine's own record, so the grade and VORP on screen are the ones the trade checker uses. */
  function score(V, items, strat) {
    var best = desc(V.rows.map(function (r) { return r.vorp3; })), n = Math.min(12, best.length), top = 0, out = {};
    for (var i = 0; i < n; i++) top += best[i] / n;
    var by = {}, curve = desc(V.rows.map(function (r) { return by[r.key] = strategyScore(r, top, strat); }));
    items.forEach(function (x) {
      var r = V.byKey[x.key], m = market(curve, x.adp);
      if (!r) return out[x.id] = { val: Math.round(m), row: null, est: true };       // not graded yet: market price only
      var v = by[x.key];
      if (strat === "rebuild" && x.adp > 0 && x.adp < 999) v = (1 - TUNE.adpShare) * v + TUNE.adpShare * m;
      out[x.id] = { val: Math.round(v), row: r, est: false };
    });
    return out;
  }
  window.DynastyDraft = { score: score, strategyScore: strategyScore, TUNE: TUNE };
})();
