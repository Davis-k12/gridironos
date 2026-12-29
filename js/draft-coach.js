/* Draft coach and simulated opponents, shared by every draft room (redraft, dynasty, chop).
   Players come in as { id, pos, val, vorp, adp }. val = the board's number (one-season VORP in redraft, market value in dynasty).
   Formats: { type, slots: { QB, RB, WR, TE, FLEX, SFLEX }, flexPos: [[...]], bench }. All the dials are in TUNE. */
(function () {
  "use strict";
  var ALL_FLEX = ["RB", "WR", "TE"], POS = ["QB", "RB", "WR", "TE"];
  var TUNE = {
    // How much an open starting spot is worth, and what each bench player after that is worth (1 = full value)
    redraft: { starter: 1.45, flex: 1.15, late: 0.6, bench: { QB: [0.25], TE: [0.3], RB: [0.85, 0.75, 0.65, 0.5, 0.35], WR: [0.85, 0.75, 0.65, 0.5, 0.35] }, over: 0.03 },
    dynasty: { starter: 1.5, flex: 1.08, late: 0.3, bench: { QB: [0.6, 0.35], TE: [0.55, 0.3], RB: [0.95, 0.9, 0.85, 0.8, 0.7, 0.6, 0.5], WR: [0.95, 0.9, 0.85, 0.8, 0.7, 0.6, 0.5] }, over: 0.03 },
    superflexQbBench: { redraft: [0.7, 0.2], dynasty: [0.9, 0.55] },
// Superflex: pull toward an unfilled QB or superflex spot, by how many QBs I have. It jumps once a round arrives without one,
    // because rivals take 2 each and waivers have no starting QBs. Same in every league size.
    superflexQb: { early: { redraft: 1.25, dynasty: 1.06 }, due: [2, 5], late: [3, 1.6] },
    floor: 20,          // what a player exactly at replacement level is worth
    fade: 25,           // points below replacement over which ADP takes over
    adpShare: 0.6,      // most that ADP can count for once a player is below replacement
    opponent: { adp: 0.7, need: 0.2, luck: 0.1 }
  };

  function slotList(f) {
    var s = f.slots, out = [], flex = (f.flexPos || []).slice().sort(function (a, b) { return a.length - b.length; });
    POS.forEach(function (p) { for (var i = 0; i < (s[p] || 0); i++) out.push([p]); });
    for (var j = 0; j < (s.FLEX || 0); j++) out.push(flex[j] || ALL_FLEX);
    for (var k = 0; k < (s.SFLEX || 0); k++) out.push(POS);
    return out;
  }
  // Most starting spots this group of positions can fill at once
  function filled(roster, slots) {
    var owner = [];
    function place(i, seen) {
      for (var j = 0; j < slots.length; j++) {
        if (seen[j] || slots[j].indexOf(roster[i]) === -1) continue;
        seen[j] = true;
        if (owner[j] === undefined || place(owner[j], seen)) { owner[j] = i; return true; }
      }
      return false;
    }
    return roster.reduce(function (n, _, i) { return n + (place(i, {}) ? 1 : 0); }, 0);
  }
  function rounds(f) {
    var bench = isFinite(f.bench) && f.bench > 0 ? Number(f.bench) : f.type === "dynasty" ? 14 : 6;
    return slotList(f).length + bench;
  }
  // Where a team stands: open spots, and what adding each position would do
  function outlook(roster, f, mode) {
    var slots = slotList(f), have = filled(roster, slots), T = TUNE[mode], left = Math.max(0, rounds(f) - roster.length), open = slots.length - have;
    var superflex = f.slots.SFLEX > 0 || f.slots.QB > 1, progress = Math.min(1, roster.length / rounds(f)), by = {};
    POS.forEach(function (p) {
      var n = roster.filter(function (x) { return x === p; }).length, own = f.slots[p] || 0;
      var starts = filled(roster.concat([p]), slots) > have, o = { count: n, fills: null, mult: 1, need: 0 };
      if (starts) {
        // A QB is the natural pick for an open superflex spot; anyone else there is only a stopgap
        var direct = n < own || (p === "QB" && superflex && n < own + (f.slots.SFLEX || 0));
        o.fills = n < own ? p : p === "QB" ? "SUPERFLEX" : openFlex(roster, p, slots) ? "FLEX" : "SUPERFLEX";
        o.mult = (direct ? T.starter : o.fills === "FLEX" ? T.flex : 1) + T.late * progress * (direct ? 1 : 0.4);
        if (p === "QB" && superflex) o.mult *= TUNE.superflexQb.early[mode] * (n < 2 && roster.length + 1 >= TUNE.superflexQb.due[n] ? TUNE.superflexQb.late[n] : 1);
        o.need = direct ? 1 : 0.7;
        // A third tight end is not a flex plan (dynasty rosters can carry one more)
        if (p === "TE" && n >= own + 1 + (mode === "dynasty" ? 1 : 0)) { o.fills = null; o.mult = T.over; o.full = true; o.need = 0; }
      } else {
        // Bench: one spare is worth something, then it falls away fast (fastest at QB and TE)
        var ladder = p === "QB" && superflex ? TUNE.superflexQbBench[mode] : T.bench[p];
        var starters = 0; while (starters < n && filled(repeat(p, starters + 1), slots) > starters) starters++;
        if (p === "TE" || p === "QB") starters = Math.min(n, Math.max(own + (p === "QB" ? f.slots.SFLEX || 0 : 0), p === "TE" && own === 0 ? 1 : 0));
        else starters = Math.min(starters, own + 1);
        var spare = n - starters;
        o.mult = spare < ladder.length ? ladder[Math.max(0, spare)] : T.over;
        o.full = spare >= ladder.length;
        o.need = o.full ? 0 : 0.4 * o.mult;
      }
      by[p] = o;
    });
    // Out of time: every pick left has to fill a starting spot
    var must = open > 0 && open >= left;
    if (must) POS.forEach(function (p) { if (!by[p].fills) { by[p].mult = 0.001; by[p].need = 0; by[p].full = true; } });
    return { open: open, left: left, must: must, by: by };
  }
  function repeat(p, n) { var a = []; for (var i = 0; i < n; i++) a.push(p); return a; }
  function openFlex(roster, p, slots) {
    var plain = slots.filter(function (s) { return s.indexOf("QB") === -1; });
    return filled(roster.concat([p]), plain) > filled(roster, plain);
  }

  // One positive number per player. Above replacement it is VORP. Below, ADP takes over a little at a time.
  function worth(x, pick, mode) {
    if (mode === "dynasty") return Math.max(1, x.val);
    if (x.val >= 0) return TUNE.floor + x.val;
    var blend = TUNE.adpShare * Math.min(1, -x.val / TUNE.fade);
    var market = Math.min(1.5, Math.exp(-(Math.min(x.adp, 400) - pick) / 40));
    return TUNE.floor * ((1 - blend) * Math.exp(x.val / TUNE.fade) + blend * market);
  }
  function why(x, o, must) {
    if (o.fills === x.pos) return "Fills an open " + x.pos + " starting spot" + (must ? ", and you are almost out of picks." : ".");
    if (o.fills) return "Fills your open " + (o.fills === "FLEX" ? "flex" : "superflex") + " spot.";
    return o.count ? "Your " + x.pos + " starters are set. Best depth left." : "Best depth left.";
  }
  /* list: available players. roster: positions I already have. Returns the list best first, with score and reason. */
  function rank(list, roster, f, mode, pick) {
    var L = outlook(roster, f, mode);
    var out = list.map(function (x) {
      var o = L.by[x.pos] || { mult: 0.001 };
      return { x: x, score: worth(x, pick, mode) * o.mult, why: why(x, o, L.must), fills: o.fills };
    }).sort(function (a, b) { return b.score - a.score || a.x.adp - b.x.adp; });
    out.open = L.open;
    return out;
  }
  /* A simulated team's pick: 70% ADP, 20% what its own roster needs, 10% luck. */
  function opponentPick(list, roster, f, mode, pick, random) {
    var L = outlook(roster, f, mode), W = TUNE.opponent, best = null, low = Infinity, span = 12 + 0.35 * pick;
    var ok = list.filter(function (x) { return !L.by[x.pos].full; });
    if (!ok.length) ok = list;
    ok.forEach(function (x) { low = Math.min(low, x.adp); });
    ok.forEach(function (x) {
      var s = W.adp * Math.max(0, 1 - (x.adp - low) / span) + W.need * L.by[x.pos].need + W.luck * (random || Math.random)();
      if (x.adp - low > span * 2) return;
      if (!best || s > best.s) best = { s: s, x: x };
    });
    return best ? best.x : null;
  }
  window.DraftCoach = { rank: rank, opponentPick: opponentPick, outlook: outlook, rounds: rounds, TUNE: TUNE };
})();
