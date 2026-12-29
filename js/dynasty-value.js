/* Dynasty Grade and 3-Year VORP, worked out for one league's own scoring, lineup and size.
   This mirrors scripts/dynasty/engine.py, trade.py and diagnosis.py. All weights come from the data file, so change them in scripts/dynasty/config.py.
   tests/test_dynasty_value.py checks that both give the same numbers. */
(function () {
  "use strict";
  var POS = ["QB", "RB", "WR", "TE"];
  var SLOT_POS = { QB: ["QB"], RB: ["RB"], WR: ["WR"], TE: ["TE"], WRRB: ["RB", "WR"], REC: ["WR", "TE"], FLEX: ["RB", "WR", "TE"], SUPER_FLEX: ["QB", "RB", "WR", "TE"] };
  var ORDER = ["QB", "RB", "WR", "TE", "WRRB", "REC", "FLEX", "SUPER_FLEX"];
  function clip(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }
  function pct(x) { return clip(x, 0, 100); }
  function sum(a) { return a.reduce(function (s, x) { return s + x; }, 0); }
  function desc(a) { return a.slice().sort(function (x, y) { return y - x; }); }
  function erf(x) {
    var t = 1 / (1 + 0.3275911 * Math.abs(x));
    var y = 1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x);
    return x < 0 ? -y : y;
  }
  function at(v, rank) {
    if (!v.length) return 0;
    var r = clip(rank, 1, v.length) - 1, i = Math.floor(r), j = Math.min(i + 1, v.length - 1);
    return v[i] + (v[j] - v[i]) * (r - i);
  }

  function open(file) {
    var C = file.config, FIT = file.fit, NOW = file.season, ST = file.stats;
    var players = file.players.map(function (r) {
      var q = { key: r[0], name: r[1], pos: r[2], age: r[3], pick: r[4], draftYear: r[5], cap: r[6], yearsLeft: r[7], rookieDeal: !!r[8], out: !!r[10], seasons: {} };
      Object.keys(r[9]).forEach(function (y) { var v = r[9][y]; q.seasons[y] = { g: v[0], snap: v[1], share: v[2], line: v[3], exp: v[4] }; });
      return q;
    });
    var iCmp = ST.indexOf("cmp"), iRec = ST.indexOf("rec"), iFd = ST.indexOf("rec_fd");

    function points(line, sc, pos) {
      var t = line[iCmp] / 5 * (Number(sc.comp_5) || 0);
      for (var i = 0; i < ST.length; i++) t += line[i] * (Number(sc[ST[i]]) || 0);
      if (pos === "TE") t += line[iRec] * (Number(sc.te_rec_bonus) || 0) + line[iFd] * (Number(sc.te_fd_bonus) || 0);
      return t;
    }
    function ageCurve(pos, age) {
      var a = C.AGE[pos];
      return Math.max(C.AGE_FLOOR, 1 - a[2] * Math.max(0, a[0] - age) - a[3] * Math.max(0, age - a[1]));
    }
    function draftScore(p) { return p && p < 260 ? 100 * Math.exp(-(p - 1) / 60) : 3; }
    // Who fills the flex spots. TE premium scoring moves some of the share to tight ends.
    function flexMix(sc) {
      var steps = C.FLEX_TE_PREMIUM || [[0, 0.1], [1, 0.1]], x = clip((Number((sc || {}).te_rec_bonus) || 0) + (Number((sc || {}).te_fd_bonus) || 0) / 2, 0, steps[steps.length - 1][0]);
      var i = 1; while (x > steps[i][0]) i++;
      var a = steps[i - 1], b = steps[i], extra = a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]) - steps[0][1], out = {};
      Object.keys(C.FLEX_MIX).forEach(function (s) {
        var mix = C.FLEX_MIX[s], te = mix.TE || 0, add = te && s !== "SUPER_FLEX" ? extra : 0;
        out[s] = {};
        Object.keys(mix).forEach(function (p) { out[s][p] = p === "TE" ? te + add : mix[p] * (1 - te - add) / (1 - te); });
      });
      return out;
    }
    function demand(lg) {
      var st = {}, out = {}, mix = flexMix(lg.scoring);
      POS.forEach(function (p) { st[p] = Number(lg.starters[p]) || 0; });
      Object.keys(mix).forEach(function (s) { Object.keys(mix[s]).forEach(function (p) { st[p] += (lg.starters[s] || 0) * mix[s][p]; }); });
      var total = sum(POS.map(function (p) { return st[p]; }));
      POS.forEach(function (p) { out[p] = { start: lg.teams * st[p], roster: lg.teams * st[p] * (1 + lg.bench * C.BENCH_HELD / total) }; });
      var twoQb = lg.starters.SUPER_FLEX > 0 || lg.starters.QB > 1;
      POS.forEach(function (p) { out[p].waiver = lg.teams * st[p] * (1 + lg.bench * (p === "QB" && twoQb ? C.SUPERFLEX_QB_HELD : C.BENCH_HELD) / total); });
      return out;
    }
    function scale(lg) {
      var out = {}, need = demand(lg);
      POS.forEach(function (p) {
        var a = { ppg: [], xppg: [], share: [], replacement: [] };
        [NOW, NOW - 1, NOW - 2].forEach(function (y) {
          var rows = players.filter(function (q) { return q.pos === p && q.seasons[y] && q.seasons[y].g >= 6; }).map(function (q) { return q.seasons[y]; });
          if (!rows.length) return;
          var v = desc(rows.map(function (r) { return points(r.line, lg.scoring, p) / r.g; }));
          var x = desc(rows.map(function (r) { return points(r.exp, lg.scoring, p) / r.g; }));
          var h = desc(rows.map(function (r) { return r.share; }));
          a.ppg.push(sum(v.slice(0, 3)) / 3); a.xppg.push(sum(x.slice(0, 3)) / 3); a.share.push(sum(h.slice(0, 3)) / 3);
          a.replacement.push(at(v, need[p].waiver + 1));
        });
        out[p] = {};
        Object.keys(a).forEach(function (k) { out[p][k] = sum(a[k]) / a[k].length; });
      });
      return out;
    }
    function components(q, sc, lg) {
      var p = q.pos, k = sc[p], d = draftScore(q.pick);
      var prior = pct(FIT.prior[p][0] + FIT.prior[p][1] * d);
      var n = { ppg: 0, xp: 0, snap: 0, share: 0 }, den = 0, games = 0, dur = [0, 0], prod = 0, opp = 0;
      C.SEASON_WEIGHTS.forEach(function (w, i) {
        var r = q.seasons[NOW - i];
        if (q.draftYear && NOW - i >= q.draftYear) { dur[0] += w * Math.min(1, (r ? r.g : 0) / 16); dur[1] += w; }
        if (!r || !r.g) return;
        var ww = w * r.g; den += ww; games += r.g;
        n.ppg += ww * points(r.line, lg.scoring, p) / r.g; n.xp += ww * points(r.exp, lg.scoring, p) / r.g;
        n.snap += ww * r.snap; n.share += ww * r.share;
      });
      var trust = games / (games + C.PRIOR_GAMES), o = C.OPP_WEIGHTS;
      if (den) {
        var lost = C.DURABILITY * (1 - (dur[1] ? dur[0] / dur[1] : 1)), yq = C.YOUNG_QB;
        if (p === "QB" && q.age < yq.under_age && q.pick && q.pick <= yq.max_pick) lost = Math.min(lost, yq.most_lost);
        prod = pct(100 * n.ppg / den / k.ppg) * (1 - lost);
        opp = o.expected_points * pct(100 * n.xp / den / k.xppg) + o.snap_share * pct(100 * n.snap / den / 0.9) + o.team_share * pct(100 * n.share / den / k.share);
      }
      var done = q.draftYear ? Math.max(0, NOW - q.draftYear + 1) : 9;
      var keep = C.DRAFT_FADE[Math.min(done, C.DRAFT_FADE.length - 1)];
      var con = pct(q.cap * (C.CONTRACT_BASE + C.CONTRACT_SECURITY * clip(q.yearsLeft / 3, 0, 1)));
      if (q.rookieDeal && done >= 2) con = Math.max(con, C.EARNED * opp);
      return {
        production: trust * prod + (1 - trust) * prior, opportunity: trust * opp + (1 - trust) * prior, capital: keep * d + (1 - keep) * con,
        age: 100 * (ageCurve(p, q.age + 1) + ageCurve(p, q.age + 2) + ageCurve(p, q.age + 3)) / 3
      };
    }
    function composite(c) { return sum(Object.keys(C.WEIGHTS).map(function (k) { return C.WEIGHTS[k] * c[k]; })); }
    function project(p, comp, age, sc, spread) {
      return FIT.years[p].map(function (f, i) {
        var k = sc[p], mu = k.ppg * (f.a + f.b * comp / 100);
        if (FIT.age_ratio) mu *= ageCurve(p, age + i + 1) / ageCurve(p, age);
        var sd = f.sd * k.ppg * (spread || 1), z = (mu - k.replacement) / sd, g = clip(f.g0 + f.g1 * comp, 0, 16);
        var above = (mu - k.replacement) * 0.5 * (1 + erf(z / Math.SQRT2)) + sd * Math.exp(-z * z / 2) / Math.sqrt(2 * Math.PI);
        return { ppg: mu, games: g, vorp: g * above };
      });
    }
    function cutsFor(comps, need) {
      var v = desc(comps), out = [];
      [[65, need.roster], [75, need.start * 1.15], [85, need.start * 0.65], [95, need.start / 6]].forEach(function (x) {
        var c = at(v, x[1]), last = out[out.length - 1];
        if (last && c <= last[0]) c = last[0] + 0.5;
        out.push([c, x[0]]);
      });
      return out;
    }
    function gradeOf(comp, cuts) {
      var pts = [[0, 40]].concat(cuts, [[Math.max(100, cuts[3][0] + 1), 99]]);
      for (var i = 1; i < pts.length; i++) if (comp <= pts[i][0]) return pts[i - 1][1] + (pts[i][1] - pts[i - 1][1]) * (comp - pts[i - 1][0]) / Math.max(1e-9, pts[i][0] - pts[i - 1][0]);
      return 99;
    }
    function label(g) { return C.BANDS.find(function (b) { return g >= b[0]; })[1]; }

    /* lg: { teams, starters: { QB, RB, WR, TE, FLEX, WRRB, REC, SUPER_FLEX }, bench, scoring } */
    function valueLeague(lg) {
      var sc = scale(lg), need = demand(lg), byKey = {};
      var rows = players.map(function (q) {
        var c = components(q, sc, lg), m = composite(c), y = project(q.pos, m, q.age, sc);
        return byKey[q.key] = { key: q.key, name: q.name, pos: q.pos, age: q.age, parts: c, composite: m, years: y, vorp3: sum(y.map(function (x) { return x.vorp; })) };
      });
      POS.forEach(function (p) {
        var g = rows.filter(function (r) { return r.pos === p; });
        if (!need[p].start) return g.forEach(function (r) { r.grade = 40; r.label = label(40); r.vorp3 = 0; r.years.forEach(function (y) { y.vorp = 0; }); });
        var cuts = cutsFor(g.map(function (r) { return r.composite; }), need[p]);
        g.forEach(function (r) { r.grade = gradeOf(r.composite, cuts); r.label = label(r.grade); });
      });
      // Rookie picks: past draft classes priced by the same engine, best to worst
      var n = 5 * lg.teams, table = []; for (var i = 0; i < n; i++) table.push(0);
      FIT.classes.forEach(function (cl) {
        var v = desc(cl.map(function (x) {
          var q = { pos: x[0], pick: x[1], draftYear: NOW + 1, age: x[2] - 1, cap: 0, yearsLeft: 0, seasons: {} };
          return need[q.pos].start ? sum(project(q.pos, composite(components(q, sc, lg)), q.age, sc, C.ROOKIE_SPREAD).map(function (y) { return y.vorp; })) : 0;
        }));
        for (var i = 0; i < n; i++) table[i] += (v[i] || 0) / FIT.classes.length;
      });
      var spots = lg.teams * (sum(Object.keys(lg.starters).map(function (s) { return lg.starters[s]; })) + lg.bench);
      var tail = desc(rows.map(function (r) { return r.vorp3; })).slice(Math.floor(spots * 0.9), Math.floor(spots));
      return { league: lg, rows: rows, byKey: byKey, scale: sc, picks: table, spot: tail.length ? sum(tail) / tail.length : 0 };
    }
    // An unknown finish uses the average of the round. Waiting a year costs a little.
    function pickValue(V, season, round) {
      var t = V.league.teams, a = (round - 1) * t;
      if (a >= V.picks.length) return 0;
      return sum(V.picks.slice(a, a + t)) / t * Math.pow(C.PICK_DISCOUNT, Math.max(0, season - NOW - 1));
    }
    function lineupValue(roster, starters) {
      var total = 0;
      [0, 1, 2].forEach(function (y) {
        var left = roster.slice().sort(function (a, b) { return b.years[y].vorp - a.years[y].vorp; });
        ORDER.forEach(function (slot) {
          for (var n = 0; n < (starters[slot] || 0); n++) {
            var i = left.findIndex(function (r) { return SLOT_POS[slot].indexOf(r.pos) !== -1; });
            if (i !== -1) total += left.splice(i, 1)[0].years[y].vorp;
          }
        });
      });
      return total;
    }
    function trade(V, aGives, bGives, aRoster, bRoster, aPicks, bPicks) {
      function tot(l) { return sum(l.map(function (r) { return r.vorp3; })); }
      var va = tot(aGives) + (aPicks || 0), vb = tot(bGives) + (bPicks || 0), extra = bGives.length - aGives.length;
      function side(gives, gets, roster, more) {
        if (!roster) return [more > 0 ? more * V.spot : 0, null];
        var after = roster.filter(function (r) { return !gives.some(function (g) { return g.key === r.key; }); }).concat(gets), cut = 0;
        for (var i = 0; i < more; i++) {
          var w = after.reduce(function (m, r) { return r.vorp3 < m.vorp3 ? r : m; });
          after.splice(after.indexOf(w), 1); cut += Math.max(V.spot, w.vorp3);
        }
        return [cut, lineupValue(after, V.league.starters) - lineupValue(roster, V.league.starters)];
      }
      var a = side(aGives, bGives, aRoster, extra), b = side(bGives, aGives, bRoster, -extra), m = C.TRADE_MIX;
      var na = vb - va - a[0], nb = va - vb - b[0];
      if (a[1] !== null && b[1] !== null) { na = m.value * na + m.lineup * a[1]; nb = m.value * nb + m.lineup * b[1]; }
      var edge = (na - nb) / 2, gap = Math.abs(edge) / Math.max(va, vb, 1);
      return { a_sends: va, b_sends: vb, a_spot_penalty: a[0], b_spot_penalty: b[0], a_lineup: a[1], b_lineup: b[1], edge_a: edge, gap: gap,
        verdict: gap <= C.FAIR_GAP ? "Fair" : edge > 0 ? "Favors A" : "Favors B" };
    }

    /* ---- Team diagnosis and trade ideas (same rules as diagnosis.py) ---- */
    var SRC = {}; players.forEach(function (q) { SRC[q.key] = q; });
    var SIDE = { Building: 0, Balanced: 1, "Win-now": 2 };
    function tot(l, k) { return sum(l.map(function (r) { return r[k]; })); }
    function mean(a) { return sum(a) / a.length; }
    function zOf(v, a) { var m = mean(a), s = Math.sqrt(mean(a.map(function (x) { return (x - m) * (x - m); }))); return s > 1e-9 ? (v - m) / s : 0; }
    function nowPpg(q, V) {
      var r = q.seasons[NOW], p = q.seasons[NOW - 1], w = C.NOW, sc = V.league.scoring;
      if (q.out || !r || !r.g) return 0;
      var a = points(r.line, sc, q.pos) / r.g, x = points(r.exp, sc, q.pos) / r.g, last = p && p.g ? points(p.line, sc, q.pos) / p.g : a;
      return Math.max(0, ((w.actual * a + w.expected * x + w.last_year * last) * r.g + V.scale[q.pos].replacement * w.steady_games) / (r.g + w.steady_games));
    }
    function byKey(a, b) { return a.key < b.key ? -1 : a.key > b.key ? 1 : 0; }
    function bestLineup(roster, starters) {
      var left = roster.slice().sort(function (a, b) { return b.now - a.now || byKey(a, b); }), out = [];
      ORDER.forEach(function (slot) {
        for (var n = 0; n < (starters[slot] || 0); n++) {
          var i = left.findIndex(function (r) { return SLOT_POS[slot].indexOf(r.pos) !== -1; });
          if (i !== -1) out.push(left.splice(i, 1)[0]);
        }
      });
      return out;
    }
    function coreGrade(roster, p, n) {
      if (!n) return 0;
      var g = desc(roster.filter(function (r) { return r.pos === p; }).map(function (r) { return r.grade; })).slice(0, n);
      return (sum(g) + 40 * (n - g.length)) / n;
    }
    function timeline(t) {
      if (t.class === C.CLASSES[0][1]) return "Win-now";
      if (t.class === C.CLASSES[3][1] || t.lean <= -C.TIMELINE_GAP) return "Building";
      return t.class === C.CLASSES[1][1] || t.lean >= C.TIMELINE_GAP ? "Win-now" : "Balanced";
    }
    function diagnose(V, league) {
      var lg = V.league, need = demand(lg), core = {};
      POS.forEach(function (p) { core[p] = need[p].start ? Math.max(1, Math.floor(need[p].start / lg.teams + 0.5)) : 0; });
      V.rows.forEach(function (r) { r.now = nowPpg(SRC[r.key], V); r.out = SRC[r.key].out; });
      var teams = league.teams.map(function (t) {
        var ro = league.players.filter(function (p) { return p.team === t.id && V.byKey[p.key]; }).map(function (p) { return V.byKey[p.key]; });
        var line = bestLineup(ro, lg.starters), pk = sum((league.picks || []).filter(function (k) { return k.owner === t.id; }).map(function (k) { return pickValue(V, k.season, k.round); }));
        var o = { id: t.id, name: t.name, mine: !!t.mine, roster: ro, lineup: line.map(function (r) { return r.key; }), now: tot(line, "now"), vorp3: tot(ro, "vorp3") + pk, picks: pk, grades: {}, diff: {}, depth: {} };
        POS.forEach(function (p) { o.grades[p] = coreGrade(ro, p, core[p]); });
        return o;
      });
      POS.forEach(function (p) {
        var avg = mean(teams.map(function (t) { return t.grades[p]; }));
        var spare = teams.map(function (t) { return sum(desc(t.roster.filter(function (r) { return r.pos === p; }).map(function (r) { return r.vorp3; })).slice(core[p])); });
        teams.forEach(function (t, i) { t.diff[p] = t.grades[p] - avg; t.depth[p] = spare[i] - mean(spare); });
      });
      var N = teams.map(function (t) { return t.now; }), L = teams.map(function (t) { return t.vorp3; });
      teams.forEach(function (t) {
        t.nowZ = zOf(t.now, N); t.futureZ = zOf(t.vorp3, L); t.lean = t.nowZ - t.futureZ;
        t.nowRank = 1 + N.filter(function (x) { return x > t.now; }).length; t.futureRank = 1 + L.filter(function (x) { return x > t.vorp3; }).length;
        t.class = C.CLASSES.find(function (c) { return t.nowZ >= c[0]; })[1]; t.timeline = timeline(t);
        t.strong = POS.filter(function (p) { return core[p] && (t.diff[p] >= C.NEED_GAP || (t.depth[p] >= C.DEPTH_GAP && t.diff[p] > -C.NEED_GAP)); });
        t.weak = POS.filter(function (p) { return core[p] && t.diff[p] <= -C.NEED_GAP; });
      });
      return { V: V, lg: lg, core: core, teams: teams, leagueNow: mean(N), leagueVorp3: mean(L) };
    }
    function judge(D, me, them, give, get) {
      function top(l) { return Math.max.apply(null, l.map(function (r) { return r.vorp3; })); }
      var bo = top(give), bi = top(get), hi = Math.max(bo, bi);
      if (Math.min(bo, bi) < C.CENTERPIECE * hi) return null;
      var a = tot(give, "vorp3"), b = tot(get, "vorp3");
      if (Math.abs(a - b) > 2 * C.VALUE_GAP * Math.max(a, b)) return null;
      var res = trade(D.V, give, get, me.roster, them.roster);
      if (res.verdict !== "Fair") return null;
      function side(t, out, inn) {
        var after = t.roster.filter(function (r) { return out.indexOf(r) === -1; }).concat(inn), g = {};
        POS.forEach(function (p) { g[p] = coreGrade(after, p, D.core[p]); });
        var used = POS.filter(function (p) { return D.core[p]; });
        var worse = t.weak.some(function (p) { return g[p] < t.grades[p] - 0.5; });
        return { pts: tot(bestLineup(after, D.lg.starters), "now") - t.now,
          fix: sum(used.filter(function (p) { return t.diff[p] < 0; }).map(function (p) { return Math.max(0, g[p] - t.grades[p]); })),
          hurt: worse ? -99 : Math.min.apply(null, used.map(function (p) { return t.diff[p] + Math.min(0, g[p] - t.grades[p]); })) };
      }
      var m = side(me, give, get), h = side(them, get, give);
      var mv = b - a - res.a_spot_penalty, tv = a - b - res.b_spot_penalty, big = Math.max(a, b);
      if (Math.abs(mv - tv) / 2 > C.VALUE_GAP * big) return null;
      if (give.length !== get.length && (bo >= bi ? mv : tv) < C.STAR_TAX * hi) return null;
      var sm = SIDE[me.timeline], st = SIDE[them.timeline], first = sm > st || (sm === st && me.now >= them.now);
      var win = first ? m.pts : h.pts, build = first ? Math.max(tv, res.b_lineup) : Math.max(mv, res.a_lineup);
      if (win < 0.5 || build <= 0) return null;
      if (Math.min(res.a_lineup, res.b_lineup) < C.LINEUP_FLOOR || Math.min(m.hurt, h.hurt) < -12 || m.fix <= 0 || h.fix <= 0) return null;
      var score = Math.min(win, 4) / 4 + Math.min(build, 60) / 60 + Math.min(m.fix, 12) / 12 + Math.min(h.fix, 12) / 12
        - 2 * res.gap - 4 * Math.abs(mv - tv) / 2 / big - 0.15 * (give.length + get.length - 2);
      function keys(l) { return l.map(function (r) { return r.key; }); }
      return { give: keys(give), get: keys(get), team: them.id, score: score, gap: res.gap, a_sends: a, b_sends: b, my_spot: res.a_spot_penalty, their_spot: res.b_spot_penalty,
        my_now: m.pts, their_now: h.pts, my_value: mv, their_value: tv, my_lineup3: res.a_lineup, their_lineup3: res.b_lineup, my_fix: m.fix, their_fix: h.fix, i_contend: first, opposite: Math.abs(sm - st) };
    }
    function packages(roster, need) {
      var pool = roster.filter(function (r) { return r.vorp3 >= C.MIN_VORP && r.grade >= C.MIN_GRADE; }).sort(function (a, b) { return b.vorp3 - a.vorp3 || byKey(a, b); }).slice(0, 14);
      function ok(r) { return need.indexOf(r.pos) !== -1; }
      var out = pool.filter(ok).map(function (r) { return [r]; });
      pool.forEach(function (x, i) { pool.slice(i + 1).forEach(function (y) { if (ok(x) || ok(y)) out.push([x, y]); }); });
      return out;
    }
    function findTrades(D, n) {
      n = n || 3;
      var me = D.teams.find(function (t) { return t.mine; }), found = [], out = [];
      if (!me) return out;
      var rank = POS.filter(function (p) { return D.core[p]; }).sort(function (a, b) { return me.diff[a] - me.diff[b]; });
      var need = rank.filter(function (p) { return me.diff[p] < 0; }), extra = me.strong.length ? me.strong : rank.slice(-1);
      if (!need.length) need = rank.slice(0, 1);
      D.teams.forEach(function (them) {
        if (them.mine || !them.roster.length) return;
        var want = extra.filter(function (p) { return them.diff[p] < 0; });
        if (!want.length) return;
        var gets = packages(them.roster, need);
        packages(me.roster, want).forEach(function (give) { gets.forEach(function (get) { var j = judge(D, me, them, give, get); if (j) found.push(j); }); });
      });
      function same(a, b) { return a.join() === b.join(); }
      function text(a, b) { return a.join() < b.join() ? -1 : a.join() > b.join() ? 1 : 0; }
      found.sort(function (a, b) { return b.opposite - a.opposite || b.score - a.score || text(a.give, b.give) || text(a.get, b.get); });
      [0, 1].forEach(function (relax) {
        found.forEach(function (j) {
          if (out.length >= n || out.indexOf(j) !== -1) return;
          if (!relax && out.some(function (o) { return o.team === j.team; })) return;
          if (out.some(function (o) { return same(o.give, j.give) || j.get.some(function (k) { return o.get.indexOf(k) !== -1; }); })) return;
          out.push(j);
        });
      });
      return out;
    }

    return { season: NOW, updated: file.updated_utc, weights: C.WEIGHTS, valueLeague: valueLeague, demand: demand, pickValue: pickValue, trade: trade, diagnose: diagnose, findTrades: findTrades };
  }
  window.DynastyValue = { open: open };
})();
