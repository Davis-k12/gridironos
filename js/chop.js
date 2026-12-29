/* Chop (guillotine) tools: draft adjustments, survival odds and FAAB bids. Also the bye planner. Numbers in, numbers out. All the dials are in TUNE. */
(function () {
  "use strict";
  var TUNE = {
    draft: {
      swing: 0.25,                // share of season points moved per 100% extra weekly swing
      early: [4, 6], earlyCost: 0.3,       // a bye in these weeks costs this much of a normal game
      stackBy: 9, stackCost: 0.15,         // each of my players already off that week (this early) adds this much of a game
      hurt: { QUESTIONABLE: 0.05, DOUBTFUL: 0.15, OUT: 0.2, IR: 0.4, PUP: 0.4, NFI: 0.4, SUS: 0.4, COV: 0.2, DNR: 0.4, NA: 0.2 },
      stash: 0.25, thin: 0.6, usable: 0.85, // bench picks: hurt stash, and anyone below this share of a replacement season
      punt: 0.5                   // punting: a bye in any other week costs this much of a game
    },
    // How much weekly scores normally swing: base + slope x points a game (2022-26). Same numbers as scripts/build_player_trends.py
    normal: { QB: [5.97, 0.094], RB: [3.84, 0.264], WR: [3.16, 0.340], TE: [2.78, 0.358] },
    faab: {
      tiers: [["min", "Minimum"], ["value", "Competitive"], ["strong", "Aggressive"], ["lock", "All-In"]],
      aim: { safe: [0.15, 0.45, 0.70], even: [0.20, 0.50, 0.75], danger: [0.25, 0.55, 0.80] },
      share: [0.03, 0.45], typical: 0.6, spread: 0.9,   // a rival's usual bid is this share of his FAAB, and how much bids vary
      interest: [0.35, 0.04, 0.15, 0.85]                 // chance a rival bids: base, per point of edge, lowest, highest
    }
  };
  var GAMES = 17;
  function clip(x, a, b) { return Math.max(a, Math.min(b, x)); }
  function cdf(z) {
    var t = 1 / (1 + 0.2316419 * Math.abs(z)), d = 0.3989423 * Math.exp(-z * z / 2);
    var p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274))));
    return z > 0 ? 1 - p : p;
  }
  function swing(pos, ppg, vol) { var n = TUNE.normal[pos] || TUNE.normal.WR; return Math.max(1, (n[0] + n[1] * ppg) * (1 + (vol || 0))); }

  /* ---- Draft ---- */
  /* x: { pos, pts (season), val (VORP), bye, status, vol }. ctx: { byes: { week: how many of mine }, puntWeek, line: replacement season points } */
  function draftAdjust(x, ctx) {
    var T = TUNE.draft, game = x.pts / GAMES, out = { val: x.val, notes: [], hurt: false };
    function take(points, note) { out.val -= points; if (note) out.notes.push(note); }
    if (x.vol) take(T.swing * x.pts * x.vol, x.vol >= 0.04 ? ["BOOM OR BUST", "amber"] : x.vol <= -0.04 ? ["STEADY", "emerald"] : null);
    if (x.bye >= T.early[0] && x.bye <= T.early[1]) take(T.earlyCost * game, ["EARLY BYE W" + x.bye, "amber"]);
    var same = (ctx.byes || {})[x.bye] || 0;
    if (same && x.bye <= T.stackBy && x.bye !== ctx.puntWeek) take(T.stackCost * game * same, same > 1 ? [same + " MORE OFF W" + x.bye, "amber"] : null);
    var h = T.hurt[String(x.status || "").toUpperCase()] || 0;
    if (h) { take(h * x.pts, null); out.hurt = h >= T.hurt.OUT; }
    out.val = Number(out.val.toFixed(1));
    out.bench = out.hurt ? T.stash : x.pts < T.usable * ctx.line ? T.thin : 1;
    return out;
  }
  // Punt plan: a bye in the punt week is free, any other week costs part of a game
  function puntAdjust(pts, bye, puntWeek) { return puntWeek && bye && bye !== puntWeek ? TUNE.draft.punt * pts / GAMES : 0; }

  /* ---- Weekly lineups and odds ---- */
  /* players: [{ id, pos, mean, sd, lock }]. slots: [{ pos: [...] }]. empty(pos list): points for a spot nobody can fill. Locked players keep their spot. */
  function bestLineup(players, slots, empty) {
    var used = {}, mean = 0, v = 0, ids = [];
    slots.map(function (s, i) { return { s: s, i: i }; }).forEach(function (o) {
      var hit = null;
      players.forEach(function (p) { if (!used[p.id] && o.s.pos.indexOf(p.pos) !== -1 && (!hit || (p.lock ? 1e6 : 0) + p.mean > (hit.lock ? 1e6 : 0) + hit.mean)) hit = p; });
      var f = empty ? empty(o.s.pos) : null;
      if (hit && (hit.lock || !f || hit.mean >= f.mean)) { used[hit.id] = true; ids.push(hit.id); mean += hit.mean; v += hit.sd * hit.sd; }
      else if (f) { mean += f.mean; v += f.sd * f.sd; }
    });
    return { mean: mean, sd: Math.sqrt(v), ids: ids };
  }
  // Chance the first team finishes last. Teams: { mean, sd }
  function lowest(me, others) {
    if (!others.length) return 0;
    if (me.sd < 0.05 && others.every(function (o) { return o.sd < 0.05; })) return others.every(function (o) { return o.mean > me.mean; }) ? 1 : 0;
    var sd = Math.max(0.05, me.sd), t = 0, w = 0;
    for (var z = -5; z <= 5; z += 0.05) {
      var x = me.mean + z * sd, d = Math.exp(-z * z / 2), p = 1;
      others.forEach(function (o) { p *= 1 - cdf((x - o.mean) / Math.max(0.05, o.sd)); });
      t += d * p; w += d;
    }
    return t / w;
  }
  function beatAverage(me, others) {
    if (!others.length) return 0.5;
    var m = others.reduce(function (s, o) { return s + o.mean; }, 0) / others.length, v = others.reduce(function (s, o) { return s + o.sd * o.sd; }, 0) / others.length;
    return cdf((me.mean - m) / Math.sqrt(me.sd * me.sd + v || 1));
  }
  // Where I stand this week. rank 1 = highest projection
  function standing(me, others) {
    var n = others.length + 1, rank = 1 + others.filter(function (o) { return o.mean > me.mean; }).length, risk = lowest(me, others);
    // Bottom three, unless I project first or am clearly safer than an even share (only possible late, with a few teams left)
    var mood = rank > n - 3 && rank > 1 && risk > 0.5 / n ? "danger" : risk <= 0.5 / n && rank <= Math.ceil(n / 2) ? "safe" : "even";
    return { rank: rank, n: n, risk: risk, mood: mood };
  }

  /* ---- FAAB ---- */
  /* Chance a bid beats every rival. rivals: their FAAB. edge: points this week above a replacement starter. */
  function winChance(bid, rivals, edge) {
    var F = TUNE.faab, I = F.interest, q = clip(I[0] + I[1] * edge, I[2], I[3]), usual = clip((edge + 6) / 25, F.share[0], F.share[1]) * F.typical;
    if (bid < 1) return 0;
    return rivals.reduce(function (p, f) {
      if (bid > f) return p;                       // he cannot outbid me
      return p * (1 - q + q * cdf(Math.log(bid / (f * usual)) / F.spread));
    }, 1);
  }
  function bidFor(aim, rivals, edge, most) {
    var lo = 1, hi = most;
    if (winChance(hi, rivals, edge) <= aim) return hi;
    while (lo < hi) { var m = (lo + hi) >> 1; if (winChance(m, rivals, edge) >= aim) hi = m; else lo = m + 1; }
    // Passing a rival's whole budget makes the odds jump, so take whichever side lands closer
    return lo > 1 && aim - winChance(lo - 1, rivals, edge) < winChance(lo, rivals, edge) - aim ? lo - 1 : lo;
  }
  /* Up to four bids, cheapest first, with the real chance each one wins. pick = the one that fits this week.
     goal = what the tier should cost. over = that is more than I hold, so the bid is stepped down to fit.
     Tiers never repeat: a dollar amount or a chance that would come out the same as the tier below is left out. */
  function bidTiers(rivals, mine, edge, mood, last) {
    var F = TUNE.faab, richest = Math.max.apply(null, [0].concat(rivals)), aims = F.aim[mood] || F.aim.even, all = richest + 1;
    var goal = aims.map(function (a) { return bidFor(a, rivals, edge, all); }).concat(all), top = Math.min(mine, all), bid = [0, 0, 0, top], fits = 0, i;
    // Tiers I can afford keep their price. The rest are spread evenly between those and everything I can usefully bid.
    while (fits < 3 && goal[fits] < top) fits++;
    for (i = 0; i < 3; i++) bid[i] = i < fits ? goal[i] : Math.floor((fits ? goal[fits - 1] : 0) + (top - (fits ? goal[fits - 1] : 0)) * (i - fits + 1) / (4 - fits));
    for (i = 0; i < 3; i++) bid[i] = Math.max(bid[i], i ? bid[i - 1] + 1 : 1);          // step up a dollar at a time when rivals are nearly broke
    for (i = 2; i >= 0; i--) bid[i] = Math.min(bid[i], Math.max(1, bid[i + 1] - 1));     // and never past the tier above
    var list = [];
    F.tiers.forEach(function (t, k) {
      var x = { id: t[0], name: t[1], bid: bid[k], goal: goal[k], over: goal[k] > mine, win: bid[k] > richest ? 0.99 : Math.min(0.985, winChance(bid[k], rivals, edge)) }, prev = list[list.length - 1];
      if (x.bid >= 1 && (!prev || (x.bid > prev.bid && x.win > prev.win))) list.push(x);
    });
    // Fewer than four useful bids: keep the names in order and call the top one All-In
    if (list.length > 1 && list.length < 4) list.forEach(function (x, k) { var n = F.tiers[k === list.length - 1 ? 3 : k]; x.id = n[0]; x.name = n[1]; });
    var pick = mood === "danger" ? (last && edge >= 3 ? 3 : 2) : mood === "safe" ? 0 : 1;
    if (edge <= 0) pick = Math.max(0, pick - 1);   // no upgrade over what is already out there
    return { list: list, pick: Math.min(pick, list.length - 1) };
  }

  window.ChopTools = { TUNE: TUNE, swing: swing, draftAdjust: draftAdjust, puntAdjust: puntAdjust, bestLineup: bestLineup, lowest: lowest, beatAverage: beatAverage, standing: standing, winChance: winChance, bidTiers: bidTiers };
})();
