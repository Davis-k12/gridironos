/* node tests/dynasty.test.js : checks the dynasty data modules without a browser */
global.window = global;
require("../js/dynasty-store.js"); // no indexedDB in Node, so this also tests the in-memory backup
require("../js/dynasty-sync.js");
require("../js/dynasty-import.js");
var S = window.DynastySync, I = window.DynastyImport, D = window.DynastyStore, A = require("assert"), n = 0;
var list = [];
function t(name, f) { list.push([name, f]); }
function fails(f, re) { try { f(); } catch (e) { A.ok(re.test(e.message + " " + (e.lines || []).join(" ")), e.message + " " + (e.lines || [])); return e; } A.fail("should have failed: " + re); }
var cols = ["key", "gsis", "pfr", "sleeper", "espn", "name", "pos", "team", "born", "draft_year", "round", "pick", "how"];
function P(k, s, e, name, pos, team) { return [k, k, null, s, e, name, pos, team, null, null, null, null, "id"]; }
var ix = S.buildIndex({ columns: cols, players: [P("g1", "101", "201", "Marvin Harrison Jr.", "WR", "HOU"), P("g2", null, null, "Marvin Harrison", "WR", null), P("g3", "103", "203", "Amon-Ra St. Brown", "WR", "DET"),
  P("g4", "104", null, "Mike Williams", "WR", "LA"), P("g5", "105", null, "Mike Williams", "WR", "NYJ"), P("g6", "106", "206", "Taysom Hill", "TE", "NO"), P("g7", "107", "207", "Rookie Guy", "RB", "LV")] });
var league = { league_id: "9", name: "Dyn", season: "2026", status: "in_season", settings: { type: 2, draft_rounds: 3, taxi_slots: 2 } };
var rosters = [
  { roster_id: 1, owner_id: "u1", players: ["101", "103", "107", "DAL"], starters: ["101", "0"], reserve: ["103"], taxi: ["107"] },
  { roster_id: 2, owner_id: "u2", players: ["104", "999"], starters: ["104"], reserve: null, taxi: null },
  { roster_id: 3, owner_id: null, players: null, starters: null }];
var traded = [{ season: "2027", round: 1, roster_id: 2, previous_owner_id: 2, owner_id: 1 }, { season: "2028", round: 2, roster_id: 1, previous_owner_id: 1, owner_id: 3 },
  { season: "2026", round: 1, roster_id: 3, owner_id: 1 }, { season: "2027", round: 3, roster_id: 1, previous_owner_id: 2, owner_id: 1 }, { season: "2030", round: 1, roster_id: 3, owner_id: 2 }];
function sl(over) { return S.fromSleeper(Object.assign({ league: league, users: [{ user_id: "u1", display_name: "kc", metadata: { team_name: "My Squad" } }, { user_id: "u2", display_name: "bob" }], rosters: rosters, traded: traded, drafts: [], isMine: function (r) { return r.owner_id === "u1"; } }, over), ix, { "999": { n: "Brand New", p: "WR", t: "KC" } }); }

t("IDs win over names", function () { A.equal(S.findPlayer(ix, { sleeper: "101", name: "Somebody Else", pos: "QB" }).player.key, "g1"); })
t("father and son are never mixed up", function () { A.equal(S.findPlayer(ix, { name: "Marvin Harrison Jr.", pos: "WR" }).player, null); A.equal(S.findPlayer(ix, { name: "Marvin Harrison Jr.", pos: "WR", nfl: "HOU" }).player.key, "g1"); });
t("same name needs the NFL team", function () { A.equal(S.findPlayer(ix, { name: "Mike Williams", pos: "WR" }).how, "several"); A.equal(S.findPlayer(ix, { name: "Mike Williams", pos: "WR", nfl: "LAR" }).player.key, "g4"); });
t("a name never steals another ID's record", function () { A.equal(S.findPlayer(ix, { espn: "555", name: "Taysom Hill", pos: "TE" }).player, null); });
t("punctuation and suffixes", function () { A.equal(S.findPlayer(ix, { name: "Amon Ra St Brown", pos: "WR" }).player.key, "g3"); });
t("Sleeper: starter, IR, taxi, bench, defense skipped", function () {
  var l = sl(), st = {}; l.players.forEach(function (p) { st[p.name] = p.status + p.team; });
  A.deepEqual(st, { "Marvin Harrison Jr.": "starter1", "Amon-Ra St. Brown": "ir1", "Rookie Guy": "taxi1", "Mike Williams": "starter2", "Brand New": "bench2" });
  A.equal(l.players.find(function (p) { return p.name === "Brand New"; }).how, "review"); A.equal(l.teams[0].name, "My Squad"); A.ok(l.teams[0].mine); A.equal(S.check(l), null);
});
t("Sleeper picks: own picks made, trades applied, used picks dropped", function () {
  var k = sl().picks, f = function (y, r, from) { return k.find(function (x) { return x.season === y && x.round === r && x.from === from; }); };
  A.equal(k.length, 3 * 3 * 3 + 1); A.equal(f(2027, 1, "2").owner, "1"); A.equal(f(2028, 2, "1").owner, "3"); A.ok(!f(2026, 1, "3")); A.equal(f(2027, 3, "1").traded, false); A.equal(f(2030, 1, "3").owner, "2");
});
t("before the rookie draft, this year's picks still count", function () { var k = sl({ league: Object.assign({}, league, { status: "pre_draft" }) }).picks; A.equal(k[0].season, 2026); A.equal(k.find(function (x) { return x.season === 2026 && x.from === "3" && x.round === 1; }).owner, "1"); });
t("startup draft rounds are not rookie rounds", function () { var l = sl({ league: Object.assign({}, league, { settings: { type: 2, draft_rounds: 25 } }) }); A.equal(Math.max.apply(null, l.picks.map(function (x) { return x.round; })), 4); A.ok(l.pickNote); });
t("only dynasty and keeper leagues are loaded", function () { A.ok(S.wantsDynasty(league)); A.ok(!S.wantsDynasty({ settings: { type: 0, max_keepers: 1 } })); A.ok(!S.wantsDynasty({ settings: { type: 3 } })); A.ok(S.wantsDynasty({ settings: { type: 1 } })); });
t("a bad sync keeps the last good copy", function () {
  return S.save(sl()).then(function () { return S.save(Object.assign(sl(), { players: [] })).then(function () { A.fail("saved a bad copy"); }, function (e) { A.ok(/no players/.test(e.message)); return D.get("sleeper_9"); }); }).then(function (l) { A.equal(l.players.length, 5); A.equal(l.log[l.log.length - 1].ok, false); });
});
t("picks survive a sync where picks did not load", function () { return S.save(sl({ traded: null })).then(function (l) { A.equal(l.picks.length, 28); A.equal(l.picksFrom, "sleeper"); }); });
t("ESPN: IDs, bench, IR, kickers skipped, imported picks kept", function () {
  var E = function (id, slot, pos, nm) { return { playerId: id, lineupSlotId: slot, playerPoolEntry: { player: { id: id, fullName: nm, defaultPositionId: pos } } }; };
  var data = { seasonId: 2026, settings: { name: "E" }, teams: [{ id: 5, name: "Mine", roster: { entries: [E(201, 4, 3, "x"), E(203, 20, 3, "y"), E(1, 17, 5, "Kicker"), E(-16004, 16, 16, "DST")] } }, { id: 6, name: "Yours", roster: { entries: [E(206, 21, 4, "z")] } }] };
  var l = S.fromEspn(data, "5", "espn_e", ix); A.deepEqual(l.players.map(function (p) { return p.key + p.status; }), ["g1starter", "g3bench", "g6ir"]); A.equal(l.picks, null);
  var withPicks = I.apply("season,round,original_team,owner_team\n2027,1,Yours,Mine\n", l, ix); A.equal(withPicks.picks[0].owner, "5");
  return S.save(withPicks).then(function () { return S.save(S.fromEspn(data, "5", "espn_e", ix)); }).then(function (again) { A.equal(again.picks.length, 1); A.equal(again.picksFrom, "file"); });
});
t("CSV: quotes, commas, Windows line ends, Excel mark, tabs", function () {
  var r = I.parseCsv('\uFEFFteam,player\r\n"A, B ""Best""",X\r\n\r\nC,"line\nbreak"'); A.equal(r[1].cells[0], 'A, B "Best"'); A.equal(r[2].cells[1], "line\nbreak"); A.equal(I.parseCsv("team\tplayer\nA\tB")[1].cells[1], "B");
});
var RO = 'Team Name,Player,Pos,NFL Team,Status\n"Smith, Jr",Amon-Ra St. Brown,WR,DET,Starter\n"Smith, Jr",Rookie Guy,RB,LV,Taxi\nBob,Mike Williams,WR,NYJ,BN\nBob,Some Kicker,K,,bench\n';
t("roster file", function () { var l = I.apply(RO, null, ix, { uid: "file_x", name: "X", myTeam: "smith, jr" }); A.equal(l.teams.length, 2); A.ok(l.teams[0].mine); A.deepEqual(l.players.map(function (p) { return p.key + p.status; }), ["g3starter", "g7taxi", "g5bench"]); A.equal(S.check(l), null); });
t("pick list round trip", function () { var l = I.apply(RO, null, ix, { uid: "file_x", name: "X", myTeam: "Bob" }); var csv = I.pickTemplate(l, [2027, 2028], 2); A.equal(csv.trim().split("\n").length, 9); var b = I.apply(csv.replace('2027,1,Bob,Bob', '2027,1,Bob,"Smith, Jr"'), l, ix); A.equal(b.picks.filter(function (k) { return k.traded; }).length, 1); });
t("JSON with both", function () { var l = I.apply(JSON.stringify({ rosters: [{ team: "A", player: "Taysom Hill", position: "TE", status: "IR" }], picks: [{ season: 2027, round: 1, original_team: "A", owner_team: "A" }] }), null, ix, { uid: "f", name: "F", myTeam: "A" }); A.equal(l.players[0].status, "ir"); A.equal(l.picks.length, 1); });
t("clear errors, by line, and nothing applied", function () {
  fails(function () { I.apply("", null, ix, {}); }, /empty/); fails(function () { I.apply("a,b\n1,2", null, ix, {}); }, /first row/); fails(function () { I.apply("{bad", null, ix, {}); }, /typo/);
  var e = fails(function () { I.apply("team,player,position,status\nA,Taysom Hill,TE,flying\n,Rookie Guy,RB,bench\nB,Rookie Guy,XX,bench\nA,Amon-Ra St. Brown,WR,\nB,Amon Ra St Brown,WR,\n", null, ix, {}); }, /need fixing/); A.equal(e.lines.length, 4); A.ok(/^line 2/.test(e.lines[0])); A.ok(/already on A/.test(e.lines[3]));
  var l = I.apply(RO, null, ix, { uid: "f", name: "F" }); fails(function () { I.apply("season,round,original_team,owner_team\n2027,1,Nobody,Bob\n1999,1,Bob,Bob\n2027,2,Bob,Bob\n2027,2,Bob,Bob", l, ix); }, /Nobody.*1999.*twice/);
  fails(function () { I.apply("season,round,original_team,owner_team\n2027,1,A,A", null, ix, {}); }, /rosters first/); fails(function () { I.apply(RO, sl(), ix); }, /already gets its rosters from Sleeper/);
});
list.reduce(function (chain, x) { return chain.then(x[1]).then(function () { n++; console.log("ok  " + x[0]); }); }, Promise.resolve())
  .then(function () { console.log(n + " of " + list.length + " passed"); })
  .catch(function (e) { console.error("FAILED: " + list[n][0], e); process.exit(1); });
