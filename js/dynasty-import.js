/* GridironOS dynasty data: CSV and JSON files, for leagues that won't sync and for future picks ESPN can't share. */
(function () {
  "use strict";
  var S = window.DynastySync;
  var TEMPLATES = {
    rosters: "team,player,position,nfl_team,status\nMy Team,Example Player,WR,DAL,starter\n",
    picks: "season,round,original_team,owner_team\n2027,1,My Team,My Team\n"
  };
  var STATUS = { starter: "starter", start: "starter", starting: "starter", bench: "bench", bn: "bench", "": "bench", ir: "ir", reserve: "ir", injured: "ir", taxi: "taxi", "taxi squad": "taxi", practice: "taxi" };
  var ALIAS = {
    team: "team", team_name: "team", fantasy_team: "team", owner: "owner", manager: "owner", player: "player", name: "player", player_name: "player",
    position: "position", pos: "position", nfl_team: "nfl_team", nfl: "nfl_team", status: "status", slot: "status", sleeper_id: "sleeper_id", espn_id: "espn_id",
    season: "season", year: "season", round: "round", rd: "round", original_team: "original_team", original_owner: "original_team", from: "original_team",
    owner_team: "owner_team", current_owner: "owner_team", owned_by: "owner_team"
  };

  // Handles quotes, commas and line breaks inside quotes, tabs or semicolons, and Excel's hidden first character
  function parseCsv(text) {
    text = String(text).replace(/^\uFEFF/, "");
    var head = text.split(/\r?\n/)[0] || "";
    var sep = [",", "\t", ";"].sort(function (a, b) { return head.split(b).length - head.split(a).length; })[0];
    var rows = [], row = [], cell = "", inQ = false;
    for (var i = 0; i < text.length; i++) {
      var ch = text[i];
      if (inQ) {
        if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') inQ = false;
        else cell += ch;
      } else if (ch === '"' && cell === "") inQ = true;
      else if (ch === sep) { row.push(cell); cell = ""; }
      else if (ch === "\n" || ch === "\r") {
        if (ch === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); rows.push(row); row = []; cell = "";
      } else cell += ch;
    }
    if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
    return rows.map(function (r, n) { return { line: n + 1, cells: r.map(function (x) { return x.trim(); }) }; })
      .filter(function (r) { return r.cells.some(Boolean); });
  }
  function rename(k) { k = String(k).toLowerCase().trim().replace(/[\s-]+/g, "_"); return ALIAS[k] || k; }

  // Returns { rosters: [...], picks: [...] }, each row carrying the line it came from
  function readFile(text) {
    var t = String(text || "").replace(/^\uFEFF/, "").trim();
    if (!t) throw new Error("The file is empty.");
    var out = { rosters: [], picks: [] };
    function sort(list) {
      list.forEach(function (r) { (r.player !== undefined ? out.rosters : r.round !== undefined ? out.picks : []).push(r); });
    }
    if (t[0] === "{" || t[0] === "[") {
      var j;
      try { j = JSON.parse(t); } catch (e) { throw new Error("This JSON file has a typo and can't be read."); }
      var fix = function (list, what) {
        if (!Array.isArray(list)) return [];
        return list.map(function (o, i) { var r = { line: what + " " + (i + 1) }; Object.keys(o || {}).forEach(function (k) { r[rename(k)] = o[k] === null ? "" : String(o[k]).trim(); }); return r; });
      };
      if (Array.isArray(j)) sort(fix(j, "item"));
      else { sort(fix(j.rosters, "roster item")); sort(fix(j.picks, "pick")); }
    } else {
      var rows = parseCsv(t), cols = rows[0].cells.map(rename);
      var isRoster = cols.indexOf("player") !== -1 && cols.indexOf("team") !== -1;
      var isPicks = ["season", "round", "original_team", "owner_team"].every(function (c) { return cols.indexOf(c) !== -1; });
      if (!isRoster && !isPicks) throw new Error("The first row should name the columns. Rosters need team and player. Picks need season, round, original_team and owner_team.");
      sort(rows.slice(1).map(function (r) { var o = { line: "line " + r.line }; cols.forEach(function (c, i) { o[c] = r.cells[i] || ""; }); return o; }));
    }
    if (!out.rosters.length && !out.picks.length) throw new Error("No players or picks were found in this file.");
    return out;
  }

  // Applies a file to a league (or starts a new one). Nothing is saved if any line has an error.
  function apply(text, base, ix, opts) {
    var f = readFile(text), errors = [], o = opts || {};
    var lg = base ? JSON.parse(JSON.stringify(base)) : { uid: o.uid, platform: "file", name: o.name || "Imported League", season: o.season || null, type: "dynasty", taxiSlots: 0, teams: [], players: [], picks: null, picksFrom: null, problems: [] };
    function err(r, msg) { errors.push(r.line + ": " + msg); }
    function teamOf(name) { var k = String(name || "").toLowerCase().trim(); return lg.teams.find(function (t) { return t.name.toLowerCase().trim() === k; }); }

    if (f.rosters.length) {
      if (base && base.platform !== "file" && base.players.length) throw new Error("This league already gets its rosters from " + (base.platform === "espn" ? "ESPN" : "Sleeper") + ". Only import picks for it.");
      var mineName = (lg.teams.find(function (t) { return t.mine; }) || {}).name || o.myTeam || "";
      lg.teams = []; lg.players = [];
      var seen = {};
      f.rosters.forEach(function (r) {
        if (!r.team) return err(r, "team is missing");
        if (!r.player) return err(r, "player is missing");
        var st = STATUS[String(r.status || "").toLowerCase()];
        if (!st) return err(r, '"' + r.status + '" is not a status. Use starter, bench, IR or taxi');
        var pos = String(r.position || "").toUpperCase();
        if (/^(K|PK|DST|D\/ST|DEF)$/.test(pos)) return;
        if (pos && !/^(QB|RB|WR|TE|FB)$/.test(pos)) return err(r, '"' + r.position + '" is not a position');
        var t = teamOf(r.team);
        if (!t) { t = { id: String(lg.teams.length + 1), name: r.team, owner: r.owner || "", mine: r.team.toLowerCase() === mineName.toLowerCase() }; lg.teams.push(t); }
        var row = S.toRow(ix, { sleeper: r.sleeper_id, espn: r.espn_id, name: r.player, pos: pos, nfl: String(r.nfl_team || "").toUpperCase().replace(/^LAR$/, "LA") }, t.id, st);
        if (seen[row.key]) return err(r, r.player + " is already on " + seen[row.key]);
        seen[row.key] = t.name;
        lg.players.push(row);
      });
      // Old picks point at the old team list
      if (!f.picks.length) { lg.picks = null; lg.picksFrom = null; }
    }
    if (f.picks.length) {
      if (!lg.teams.length) throw new Error("Import the rosters first, so the picks have teams to belong to.");
      var got = {}, picks = [];
      f.picks.forEach(function (r) {
        var y = Number(r.season), n = Number(r.round);
        if (!(y >= 2020 && y <= 2045 && y % 1 === 0)) return err(r, '"' + r.season + '" is not a season');
        if (!(n >= 1 && n <= 30 && n % 1 === 0)) return err(r, '"' + r.round + '" is not a round');
        var a = teamOf(r.original_team), b = teamOf(r.owner_team);
        if (!a) return err(r, 'no team is named "' + r.original_team + '"');
        if (!b) return err(r, 'no team is named "' + r.owner_team + '"');
        var k = y + "|" + n + "|" + a.id;
        if (got[k]) return err(r, a.name + "'s " + y + " round " + n + " pick is listed twice");
        got[k] = true;
        picks.push({ season: y, round: n, from: a.id, owner: b.id, traded: a.id !== b.id });
      });
      lg.picks = picks.sort(function (a, b) { return a.season - b.season || a.round - b.round || Number(a.from) - Number(b.from); });
      lg.picksFrom = "file";
    }
    if (errors.length) { var e = new Error(errors.length + " line" + (errors.length === 1 ? "" : "s") + (errors.length === 1 ? " needs" : " need") + " fixing"); e.lines = errors; throw e; }
    return lg;
  }

  // Fills in the pick template with the league's real team names, so only the traded picks need changing
  function pickTemplate(lg, seasons, rounds) {
    var q = function (s) { return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
    var out = "season,round,original_team,owner_team\n", name = {};
    if (!lg || !lg.teams.length) return TEMPLATES.picks;
    lg.teams.forEach(function (t) { name[t.id] = t.name; });
    (lg.picks || S.makePicks(lg.teams.map(function (t) { return t.id; }), seasons, rounds, [])).forEach(function (p) {
      out += p.season + "," + p.round + "," + q(name[p.from]) + "," + q(name[p.owner]) + "\n";
    });
    return out;
  }

  window.DynastyImport = { TEMPLATES: TEMPLATES, parseCsv: parseCsv, readFile: readFile, apply: apply, pickTemplate: pickTemplate };
})();
