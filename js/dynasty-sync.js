/* GridironOS dynasty data: turns Sleeper and ESPN answers into one shape, with every player tied to one record.

   League: { uid, platform, name, season, type, syncedAt, teams, players, picks, picksFrom, problems, log }
     teams:   { id, name, owner, mine }
     players: { key, team, status: starter|bench|ir|taxi, name, pos, nfl, how, sleeper, espn }
     picks:   { season, round, from (original team), owner, traded }                                              */
(function () {
  "use strict";
  var FUTURE_YEARS = 3;       // how far ahead Sleeper lets teams trade
  var DEFAULT_ROUNDS = 4;
  var ESPN_POS = { 1: "QB", 2: "RB", 3: "WR", 4: "TE" };
  var SKILL = { QB: 1, RB: 1, WR: 1, TE: 1 };

  function nameKey(s) {
    s = String(s || "").toLowerCase().replace(/-/g, " ").replace(/[^a-z ]/g, "").trim().replace(/\s+(jr|sr|ii|iii|iv|v)$/, "");
    return s.replace(/ /g, "");
  }
  var TEAM_FIX = { LAR: "LA", JAC: "JAX", WSH: "WAS" };
  function idText(x) { return x === undefined || x === null || x === "" ? null : String(x); }

  /* ---- Player records ---- */
  function buildIndex(file) {
    var ix = { byKey: {}, bySleeper: {}, byEspn: {}, byName: {}, count: 0 };
    if (!file || !Array.isArray(file.players) || !Array.isArray(file.columns)) return ix;
    var c = {};
    file.columns.forEach(function (n, i) { c[n] = i; });
    file.players.forEach(function (r) {
      var p = {
        key: r[c.key], gsis: r[c.gsis], pfr: r[c.pfr], sleeper: r[c.sleeper], espn: r[c.espn], name: r[c.name], pos: r[c.pos], nfl: r[c.team],
        born: r[c.born], draftYear: r[c.draft_year], round: r[c.round], pick: r[c.pick]
      };
      ix.byKey[p.key] = p;
      if (p.sleeper) ix.bySleeper[p.sleeper] = p;
      if (p.espn) ix.byEspn[p.espn] = p;
      var k = nameKey(p.name) + "|" + p.pos;
      (ix.byName[k] = ix.byName[k] || []).push(p);
      ix.count++;
    });
    return ix;
  }
  // An ID always wins. A name is only used when exactly one player fits.
  function findPlayer(ix, q) {
    var s = idText(q.sleeper), e = idText(q.espn);
    var hit = (s && ix.bySleeper[s]) || (e && ix.byEspn[e]);
    if (hit) return { player: hit, how: "id" };
    var pos = q.pos === "FB" ? "RB" : q.pos;
    var named = [];
    (pos ? [pos] : Object.keys(SKILL)).forEach(function (x) { named = named.concat(ix.byName[nameKey(q.name) + "|" + x] || []); });
    // A record that already belongs to a different ID on this site is somebody else
    named = named.filter(function (p) { return !(s && p.sleeper && p.sleeper !== s) && !(e && p.espn && p.espn !== e); });
    if (named.length > 1 && q.nfl) {
      var same = named.filter(function (p) { return p.nfl === (TEAM_FIX[q.nfl] || q.nfl); });
      if (same.length === 1) named = same;
    }
    return named.length === 1 ? { player: named[0], how: "name" } : { player: null, how: named.length ? "several" : "none" };
  }
  function toRow(ix, q, team, status) {
    var f = findPlayer(ix, q), p = f.player;
    var own = idText(q.sleeper) ? "sleeper:" + q.sleeper : idText(q.espn) ? "espn:" + q.espn : "name:" + nameKey(q.name) + "|" + (q.pos || "");
    return {
      key: p ? p.key : own, team: String(team), status: status, how: p ? f.how : "review",
      name: (p && p.name) || q.name || "Player " + (q.sleeper || q.espn), pos: (p && p.pos) || q.pos || "", nfl: (p && p.nfl) || q.nfl || "",
      sleeper: idText(q.sleeper) || (p && p.sleeper) || null, espn: idText(q.espn) || (p && p.espn) || null
    };
  }

  /* ---- Future picks ---- */
  // Sleeper only reports picks that changed hands, so start with every team owning its own and then apply the trades
  function makePicks(teamIds, seasons, rounds, traded) {
    var at = {}, list = [];
    function add(season, round, from) {
      var p = { season: Number(season), round: Number(round), from: String(from), owner: String(from), traded: false };
      at[p.season + "|" + p.round + "|" + p.from] = p;
      list.push(p);
      return p;
    }
    seasons.forEach(function (s) { for (var r = 1; r <= rounds; r++) teamIds.forEach(function (t) { add(s, r, t); }); });
    var known = {};
    teamIds.forEach(function (t) { known[String(t)] = true; });
    (traded || []).forEach(function (t) {
      if (Number(t.season) < seasons[0] || !known[String(t.roster_id)] || !known[String(t.owner_id)]) return;
      var p = at[Number(t.season) + "|" + Number(t.round) + "|" + t.roster_id] || add(t.season, t.round, t.roster_id);
      p.owner = String(t.owner_id);
      p.traded = p.owner !== p.from;
    });
    return list.sort(function (a, b) { return a.season - b.season || a.round - b.round || Number(a.from) - Number(b.from); });
  }

  /* ---- Sleeper ---- */
  function wantsDynasty(lg) {
    var s = (lg && lg.settings) || {};
    return Number(s.type) === 1 || Number(s.type) === 2 || Number(s.taxi_slots) > 0 || Number(s.max_keepers) > 1;
  }
  function fromSleeper(d, ix, directory) {
    var lg = d.league, set = lg.settings || {}, season = Number(lg.season) || new Date().getFullYear();
    var users = {}, problems = [];
    (d.users || []).forEach(function (u) { users[u.user_id] = u; });
    var teams = d.rosters.map(function (r) {
      var u = users[r.owner_id] || {};
      return { id: String(r.roster_id), name: (u.metadata && u.metadata.team_name) || u.display_name || "Team " + r.roster_id, owner: u.display_name || "", mine: !!d.isMine(r) };
    });
    var players = [];
    d.rosters.forEach(function (r) {
      function has(list) { var m = {}; (list || []).forEach(function (x) { m[String(x)] = true; }); return m; }
      var start = has(r.starters), ir = has(r.reserve), taxi = has(r.taxi), all = has(r.players);
      // Sleeper keeps IR and taxi players in the main list too. Add any it leaves out.
      Object.keys(ir).concat(Object.keys(taxi)).forEach(function (x) { all[x] = true; });
      Object.keys(all).forEach(function (sid) {
        if (sid === "0") return;
        var s = (directory && directory[sid]) || null;
        if (!ix.bySleeper[sid] && !/^\d+$/.test(sid)) return; // team defenses use letters
        if (!ix.bySleeper[sid] && !s) { problems.push({ sleeper: sid, team: String(r.roster_id) }); return; }
        players.push(toRow(ix, { sleeper: sid, name: s && s.n, pos: s && s.p, nfl: s && s.t !== "FA" ? s.t : "" }, r.roster_id,
          taxi[sid] ? "taxi" : ir[sid] ? "ir" : start[sid] ? "starter" : "bench"));
      });
    });
    // Once this season's draft is done, the next picks to own are next year's
    var drafted = (d.drafts || []).some(function (x) { return Number(x.season) === season && x.status === "complete"; })
      || ["in_season", "post_season", "complete"].indexOf(lg.status) !== -1;
    var first = season + (drafted ? 1 : 0), seasons = [];
    for (var y = 0; y < FUTURE_YEARS; y++) seasons.push(first + y);
    var rounds = Number(set.draft_rounds) || 0, note = "";
    // A startup draft can leave a full-roster number here, which isn't the rookie draft
    if (rounds < 1 || rounds > 8) {
      rounds = Math.max.apply(null, [DEFAULT_ROUNDS].concat((d.traded || []).map(function (t) { return Number(t.round) || 0; }).filter(function (n) { return n <= 8; })));
      note = "Sleeper did not say how many rookie rounds this league has, so " + rounds + " were assumed.";
    }
    return {
      uid: "sleeper_" + lg.league_id, platform: "sleeper", name: lg.name || "Sleeper League", season: season, previous: lg.previous_league_id || null,
      type: { 1: "keeper", 2: "dynasty", 3: "chop" }[set.type] || "redraft", taxiSlots: Number(set.taxi_slots) || 0,
      teams: teams, players: players, picks: d.traded ? makePicks(teams.map(function (t) { return t.id; }), seasons, rounds, d.traded) : null,
      picksFrom: d.traded ? "sleeper" : null, pickNote: note, problems: problems
    };
  }

  /* ---- ESPN (rosters only: ESPN has no future picks to read) ---- */
  function fromEspn(data, myTeamId, uid, ix) {
    var players = [];
    var teams = (data.teams || []).map(function (t) {
      ((t.roster && t.roster.entries) || []).forEach(function (en) {
        var p = (en.playerPoolEntry && en.playerPoolEntry.player) || {};
        var pos = ESPN_POS[p.defaultPositionId];
        var id = idText(en.playerId) || idText(p.id);
        if (p.defaultPositionId !== undefined && !pos) return; // kickers and defenses
        var slot = Number(en.lineupSlotId);
        players.push(toRow(ix, { espn: id, name: p.fullName, pos: pos }, t.id, slot === 21 ? "ir" : slot === 20 ? "bench" : "starter"));
      });
      return { id: String(t.id), name: t.name || "Team " + t.id, owner: "", mine: String(t.id) === String(myTeamId) };
    });
    var keep = Number((((data.settings || {}).draftSettings) || {}).keeperCount) || 0;
    return {
      uid: uid, platform: "espn", name: (data.settings && data.settings.name) || "ESPN League", season: Number(data.seasonId) || null,
      type: keep > 0 ? "keeper" : "redraft", taxiSlots: 0, teams: teams, players: players, picks: null, picksFrom: null, problems: []
    };
  }

  /* ---- Safety check before anything is saved ---- */
  function check(lg) {
    if (!lg.teams.length) return "no teams came back";
    if (!lg.players.length) return "no players came back";
    var ids = {}, seen = {}, bad = null;
    lg.teams.forEach(function (t) { ids[t.id] = true; });
    lg.players.forEach(function (p) {
      if (!ids[p.team]) bad = bad || p.name + " is on a team that does not exist";
      if (seen[p.key]) bad = bad || p.name + " is listed twice";
      seen[p.key] = true;
    });
    (lg.picks || []).forEach(function (k) { if (!ids[k.owner] || !ids[k.from]) bad = bad || "a " + k.season + " pick belongs to a team that does not exist"; });
    return bad;
  }

  // Saves a new copy only if it passes the check. Imported picks survive a sync that has none of its own.
  function save(lg) {
    var why = check(lg), store = window.DynastyStore, now = Date.now();
    return store.get(lg.uid).then(function (old) {
      var log = ((old && old.log) || []).slice(-9);
      if (why) {
        if (!old) throw new Error(why);
        old.log = log.concat([{ at: now, ok: false, note: why }]);
        return store.put(old).then(function () { throw new Error(why); });
      }
      if (!lg.picks && old && old.picks) {
        var ids = {};
        lg.teams.forEach(function (t) { ids[t.id] = true; });
        var keep = old.picks.filter(function (k) { return ids[k.owner] && ids[k.from]; });
        if (keep.length) { lg.picks = keep; lg.picksFrom = old.picksFrom; }
      }
      lg.syncedAt = now;
      lg.log = log.concat([{ at: now, ok: true, note: lg.players.length + " players, " + (lg.picks ? lg.picks.length + " picks" : "no picks") }]);
      return store.put(lg).then(function () { return lg; });
    });
  }

  window.DynastySync = {
    nameKey: nameKey, buildIndex: buildIndex, findPlayer: findPlayer, toRow: toRow, makePicks: makePicks,
    wantsDynasty: wantsDynasty, fromSleeper: fromSleeper, fromEspn: fromEspn, check: check, save: save
  };
})();
