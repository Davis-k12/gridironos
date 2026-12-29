/* Part of tests/verify_draft.py. Runs the real app code (index.html and js/) without a browser and checks every draft room.
   Prints one JSON object. The draft board is made from public season stats, with a made-up ADP, because the repo holds no ADP. */
const fs = require("fs"), vm = require("vm"), path = require("path"), R = path.join(__dirname, ".."), DRAFTS = Number(process.argv[2]) || 100;
const read = f => JSON.parse(fs.readFileSync(path.join(R, "data", f + ".json"), "utf8"));

/* ---- A page with nothing on it, enough for the app to start ---- */
const el = () => ({ innerHTML: "", textContent: "", value: "", style: {}, dataset: {}, classList: { add() {}, remove() {}, toggle() {}, contains: () => false }, setAttribute() {}, getAttribute: () => null,
  addEventListener() {}, appendChild() {}, querySelector: () => null, querySelectorAll: () => [], focus() {}, remove() {} });
const els = {}, store = {}, w = { console, URLSearchParams, setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {}, addEventListener() {}, fetch: () => new Promise(() => {}),
  navigator: { onLine: true, userAgent: "test" }, location: { search: "", href: "https://test/", origin: "https://test", pathname: "/" }, matchMedia: () => ({ matches: false, addEventListener() {} }),
  localStorage: { getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; } },
  document: { getElementById: i => els[i] = els[i] || el(), querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, createElement: el, body: el(), head: el(), documentElement: el(), activeElement: null, hidden: false } };
w.window = w; const cx = vm.createContext(w), html = fs.readFileSync(path.join(R, "index.html"), "utf8");
for (const m of html.matchAll(/<script src="\.\/(js\/[^"]+)"/g)) vm.runInContext(fs.readFileSync(path.join(R, m[1]), "utf8"), cx);
const main = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes("function renderDraftTab(")), end = main.lastIndexOf("})();");
vm.runInContext(main.slice(0, end) + "\nwindow.__app = function (c) { return eval(c); };\n" + main.slice(end), cx);
const app = w.__app, S = app("state"), page = () => els["app-viewport"].innerHTML;
let seed = 1; w.__rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647; vm.runInContext("Math.random = function () { return window.__rnd(); }", cx);
const rnd = w.__rnd;

const out = { checks: [], tables: {}, info: {} };
const ck = (group, name, ok, detail) => out.checks.push({ group, name, ok: !!ok, detail: detail === undefined ? "" : String(detail) });

/* ---- Data: the live files, plus a draft board built from this season's real stat lines ---- */
const file = read("dynasty_values"), ids = read("player_ids"), radar = read("weekly_radar"), trends = read("player_trends"), DYN = w.DynastySync, ix = DYN.buildIndex(ids);
w.__in = { file, trends, ix };
app("valueEngine = DynastyValue.open(window.__in.file); trends = window.__in.trends; trendsAsked = true; draftIndex = window.__in.ix; initDemoChop(); state.live.byId = {}");
const ENG = w.DynastyValue.open(JSON.parse(JSON.stringify(file)));   // a second, untouched copy of the engine to compare against
const PPR = app("JSON.parse(JSON.stringify(SCORING_PRESETS.full_ppr))"), score = te => Object.assign({}, PPR, { te_rec_bonus: te, te_fd_bonus: 0 });
const F = (type, teams, sf, o) => Object.assign({ type, teams, slots: { QB: 1, RB: 2, WR: 2, TE: 1, FLEX: 2, SFLEX: sf ? 1 : 0 }, flexPos: [], bench: type === "dynasty" ? 14 : 6 }, o);
const FIX = { LA: "LAR" }, st = file.stats, col = n => st.indexOf(n);
const lgOf = (f, te) => ({ teams: f.teams, starters: { QB: 1, RB: 2, WR: 2, TE: 1, FLEX: 2, WRRB: 0, REC: 0, SUPER_FLEX: f.slots.SFLEX }, bench: f.bench, scoring: score(te) });
const V1 = ENG.valueLeague(lgOf(F("dynasty", 12, 0), 0)), V2 = ENG.valueLeague(lgOf(F("dynasty", 12, 1), 0));
let rows = file.players.filter(r => { const s = r[9][file.season]; return s && s[0] >= 5 && ix.byKey[r[0]] && ix.byKey[r[0]].sleeper; }).map(r => {
  const s = r[9][file.season], x = ix.byKey[r[0]], g = n => s[3][col(n)] / s[0] * 16, n = r[1].split(" ");
  return { key: r[0], player_id: x.sleeper, team: FIX[x.nfl] || x.nfl, player: { first_name: n[0], last_name: n.slice(1).join(" "), position: r[2] },
    stats: { pass_yd: g("pass_yd"), pass_td: g("pass_td"), pass_int: g("int"), rush_yd: g("rush_yd"), rush_td: g("rush_td"), rush_att: 0, rec: g("rec"), rec_yd: g("rec_yd"), rec_td: g("rec_td") } };
});
// ADP = rank by value with some disagreement mixed in, so it is close to the app's view but not the same
function adp(val, tag) { const l = rows.map(r => ({ r, v: val(r) })).sort((a, b) => b.v - a.v); l.forEach((x, i) => x.k = (i + 1) * Math.exp((rnd() + rnd() - 1) * .35)); l.sort((a, b) => a.k - b.k).forEach((x, i) => { x.r.stats[tag] = i + 1; }); }
const vorp = (r, f) => { S.leagueFormat = f; S.scoring = PPR; const s = r.stats, raw = { py: s.pass_yd, ptd: s.pass_td, pi: s.pass_int, ry: s.rush_yd, rtd: s.rush_td, re: s.rec, rcy: s.rec_yd, rct: s.rec_td }; w.__r = raw; return app(`draftPoints(window.__r, "${r.player.position}", state.scoring) - draftBaseline("${r.player.position}", state.scoring, state.leagueFormat)`); };
adp(r => vorp(r, F("redraft", 12, 0)), "adp_ppr"); adp(r => vorp(r, F("redraft", 12, 1)), "adp_2qb"); adp(r => V1.byKey[r.key].vorp3, "adp_dynasty_ppr"); adp(r => V2.byKey[r.key].vorp3, "adp_dynasty_2qb");
w.__rows = rows; w.__ages = {}; app("DRAFT_POOL = buildDraftPool(window.__rows, window.__ages); baselineCache = {}");
const pool = app("DRAFT_POOL"); out.info.pool = pool.length;

function league(f, te, dyn) { S.leagueFormat = f; S.scoring = score(te); S.activeLeagueUid = dyn ? dyn.uid : "t"; S.isLive = !!dyn; S.dynasty = { uid: S.activeLeagueUid, league: dyn || null, note: "", fresh: true }; S.draftOwner = null; app("ensureDraftLoaded(); state.draft = freshDraft(); state.mcCache = {}; tagCache = null"); }

/* ---- Rosters the way Sleeper and ESPN send them ---- */
function deal(V, teams, size, weakAt) {   // weakAt: a position where my team (1) gets only leftovers
  const free = V.rows.filter(r => ix.byKey[r.key] && ix.byKey[r.key].sleeper && ix.byKey[r.key].espn).sort((a, b) => b.vorp3 - a.vorp3), team = Array.from({ length: teams }, () => []);
  const cap = { QB: 3, RB: 8, WR: 8, TE: 3 };
  for (let n = 0; n < teams * size; n++) { const t = Math.floor(n / teams) % 2 ? teams - 1 - n % teams : n % teams, c = p => team[t].filter(x => x.pos === p).length;
    const i = free.findIndex(r => c(r.pos) < cap[r.pos] && !(t === 0 && r.pos === weakAt && n < teams * (size - 6))); team[t].push(free.splice(i, 1)[0]); }
  return team;
}
function sleeper(team) {
  return DYN.fromSleeper({ league: { league_id: "9", name: "Test", season: "2026", status: "in_season", settings: { type: 2, draft_rounds: 4, taxi_slots: 3 } }, users: [], traded: [], drafts: [], isMine: r => r.roster_id === 1,
    rosters: team.map((t, i) => { const s = t.map(r => ix.byKey[r.key].sleeper), n = s.length; return { roster_id: i + 1, owner_id: "u" + i, starters: s.slice(0, 8), taxi: s.slice(n - 2), reserve: s.slice(n - 4, n - 2), players: s.slice(0, n - 2) }; }) }, ix, {});
}
function espn(team) {
  return DYN.fromEspn({ seasonId: 2026, settings: { name: "Test", draftSettings: { keeperCount: 3 } }, teams: team.map((t, i) => ({ id: i + 1, name: "T" + i, roster: { entries: t.map((r, k) => ({ playerId: Number(ix.byKey[r.key].espn), lineupSlotId: k > t.length - 3 ? 21 : k < 8 ? 2 : 20,
    playerPoolEntry: { player: { id: Number(ix.byKey[r.key].espn), fullName: "Wrong Name", defaultPositionId: { QB: 1, RB: 2, WR: 3, TE: 4 }[r.pos] } } })) } })) }, 1, "espn_9", ix);
}

/* ==== 2. Same numbers in every room ==== */
{
  const G = "2. Same numbers everywhere"; let compared = 0, off = 0, scoreOff = 0, trade = 0, tradeOff = 0;
  for (const teams of [8, 10, 12, 14]) for (const sf of [0, 1]) for (const te of [0, .5, 1]) {
    const f = F("dynasty", teams, sf); league(f, te);
    const V = ENG.valueLeague(app("valueSettings(null)")), best = V.rows.map(r => r.vorp3).sort((a, b) => b - a).slice(0, 12), top = best.reduce((a, b) => a + b, 0) / 12;
    for (const s of ["win_now", "productive_struggle", "rebuild"]) app(`dynastyBoard(DRAFT_POOL, "${s}")`).forEach(x => {
      if (!x.row) return; const r = V.byKey[x.row.key]; compared++; if (x.row.grade !== r.grade || x.row.vorp3 !== r.vorp3) off++;
      // Win-Now rebuilt by hand from the engine's own numbers. Any extra TE bonus would show up here.
      if (s === "win_now") { const want = Math.round(.6 * 3 * r.years[0].vorp + .4 * (.85 * r.vorp3 + .15 * Math.max(0, r.grade - 40) / 59 * top)); if (want !== x.val) scoreOff++; }
    });
  }
  ck(G, "Grade and 3-Year VORP identical in the draft room and the shared engine", !off && compared > 10000, `${compared} comparisons, 24 league types x 3 strategies, ${off} different`);
  ck(G, "Win-Now is only 60% next year + 40% long term (no second TE bonus)", !scoreOff, `${scoreOff} scores off`);
  for (const [n, make] of [["Sleeper", sleeper], ["ESPN", espn]]) {
    const f = F(n === "ESPN" ? "keeper" : "dynasty", 12, 1); league(f, .5); const lg = make(deal(ENG.valueLeague(app("valueSettings(null)")), 12, 20)); league(f, .5, lg);
    const T = {}; lg.teams.forEach(t => app(`sideItems("${t.id}")`).forEach(x => { if (x.row) T[x.row.key] = x; }));
    app('dynastyBoard(DRAFT_POOL, "rebuild")').forEach(x => { const t = x.row && T[x.row.key]; if (t) { trade++; if (t.v !== x.row.vorp3 || t.g !== x.row.grade) tradeOff++; } });
  }
  ck(G, "Trade checker shows the same values (Sleeper and ESPN leagues)", !tradeOff && trade > 200, `${trade} rostered players, ${tradeOff} different`);
}

/* ==== League size, superflex, TE premium ==== */
{
  const G = "3. League size, superflex, TE premium", t = [], w1 = [], w2 = [], r1 = [], r2 = [], elite = [];
  for (const n of [8, 10, 12, 14]) {
    const a = ENG.demand(lgOf(F("dynasty", n, 0), 0)).QB.waiver, b = ENG.demand(lgOf(F("dynasty", n, 1), 0)).QB.waiver, c = app(`draftDemand("QB", ${JSON.stringify(F("redraft", n, 0))})`), d = app(`draftDemand("QB", ${JSON.stringify(F("redraft", n, 1))})`);
    w1.push(a); w2.push(b); r1.push(c); r2.push(d);
    const place = {}; for (const m of ["dynasty", "redraft"]) { league(F(m, n, 1), 0); const l = m === "dynasty" ? app('dynastyBoard(DRAFT_POOL,"win_now")').sort((x, y) => y.val - x.val) : pool.map(p => { w.__p = p; return { p, val: app('scoreDraftAsset(window.__p,"redraft","balanced").val') }; }).sort((x, y) => y.val - x.val);
      place[m] = l.map((x, i) => x.p.pos === "QB" ? i + 1 : 0).filter(Boolean).slice(0, 3); elite.push([m, n, place[m]]); }
    t.push([n + " teams", "QB" + a.toFixed(0), "QB" + b.toFixed(0), "QB" + c.toFixed(0), "QB" + d.toFixed(0), place.dynasty.join(", "), place.redraft.join(", ")]);
  }
  out.tables.scaling = t; const up = a => a.every((x, i) => !i || x > a[i - 1]);
  ck(G, "QB replacement line gets deeper with every league size", up(w1) && up(w2) && up(r1) && up(r2)); ck(G, "QB replacement line is deeper in superflex at every size", w1.every((x, i) => w2[i] > x && r2[i] > r1[i]));
  const late = elite.filter(e => e[2][0] > 2 * e[1]); ck(G, "Superflex board puts the top QB in the first two rounds, every size", !late.length, late.map(e => `${e[0]} ${e[1]} teams: #${e[2][0]}`).join(", "));
  const share = te => ENG.demand(Object.assign(lgOf(F("dynasty", 12, 0), te), { starters: { QB: 0, RB: 0, WR: 0, TE: 0, FLEX: 1, WRRB: 0, REC: 0, SUPER_FLEX: 0 } })), pct = [0, .5, 1].map(te => share(te).TE.start / 12), all = [0, .5, 1].map(te => { const d = share(te); return ["QB", "RB", "WR", "TE"].reduce((s, p) => s + d[p].start / 12, 0); });
  ck(G, "TE flex share is 10% / 20% / 25% at +0 / +0.5 / +1.0", [.1, .2, .25].every((x, i) => Math.abs(pct[i] - x) < 1e-9), pct.map(x => (x * 100).toFixed(1) + "%").join(", ")); ck(G, "Flex shares still add to 100%", all.every(x => Math.abs(x - 1) < 1e-9));
}

/* ==== 4. Simulated drafts, played through the real screens ==== */
const slotsOf = f => { const s = []; ["QB", "RB", "WR", "TE"].forEach(p => { for (let i = 0; i < f.slots[p]; i++) s.push([p]); }); for (let i = 0; i < f.slots.FLEX; i++) s.push(["RB", "WR", "TE"]); for (let i = 0; i < f.slots.SFLEX; i++) s.push(["QB", "RB", "WR", "TE"]); return s; };
function empty(roster, f) { const s = slotsOf(f), own = []; const go = (i, seen) => s.some((x, j) => { if (seen[j] || !x.includes(roster[i])) return false; seen[j] = 1; if (own[j] === undefined || go(own[j], seen)) { own[j] = i; return true; } return false; }); roster.forEach((_, i) => go(i, {})); return s.length - own.filter(x => x !== undefined).length; }
const coachId = () => { const m = page().match(/coach-pick[\s\S]*?data-by="ME" data-id="([^"]+)"/); return m && m[1]; };
function draft(mode, slot, rounds) {
  const ws = S.draft[mode]; ws.slot = slot; const ids = [];
  for (let i = 0; i < rounds; i++) { app(`simToMyPick("${mode}")`); app(`renderDraftTab("${mode}")`); const id = coachId(); if (!id) break; ids.push(id); w.__id = id; app(`draftOne(state.draft["${mode}"], draftPlayer(window.__id), "ME")`); }
  const rank = Object.values(ws.drafted), me = ids.map(i => ws.drafted[i]); return { ws, me, all: rank };
}
const place = f => k => k % 3 === 0 ? 1 + Math.floor(k / 3) % 2 : k % 3 === 1 ? Math.ceil(f.teams / 2) + Math.floor(k / 3) % 2 : f.teams - Math.floor(k / 3) % 2;
const SIMS = [["Redraft 1-QB", "redraft", F("redraft", 12, 0), "balanced"], ["Redraft 1-QB Hero-RB", "redraft", F("redraft", 12, 0), "hero_rb"], ["Redraft 1-QB Zero-RB", "redraft", F("redraft", 12, 0), "zero_rb"], ["Redraft superflex", "redraft", F("redraft", 12, 1), "balanced"],
  ["Dynasty 1-QB Win-Now", "dynasty", F("dynasty", 12, 0), "win_now"], ["Dynasty SF Win-Now", "dynasty", F("dynasty", 12, 1), "win_now"], ["Dynasty SF Struggle", "dynasty", F("dynasty", 12, 1), "productive_struggle"], ["Dynasty SF Rebuild", "dynasty", F("dynasty", 12, 1), "rebuild"], ["Dynasty SF 8-team", "dynasty", F("dynasty", 8, 1), "win_now"], ["Dynasty SF 10-team", "dynasty", F("dynasty", 10, 1), "win_now"], ["Dynasty SF 14-team", "dynasty", F("dynasty", 14, 1), "win_now"], ["Redraft SF 8-team", "redraft", F("redraft", 8, 1), "balanced"], ["Chop 14-team", "redraft", F("chop", 14, 0), "balanced"], ["Chop, chop mode off", "redraft", F("chop", 14, 0), "balanced"]];
const T = [], sum = {}, only = process.argv[3]; const swing = d => { const p = pool.find(x => x.name === d.name && x.pos === d.pos), t = p && trends.players[app("draftKey")(p)]; return t && t.vol || 0; };
// Each kind of draft runs as its own process, as many at once as the computer allows
if (only === undefined) {
  const os = require("os"), sab = new Int32Array(new SharedArrayBuffer(4)), wait = SIMS.map((_, i) => i), tmp = fs.mkdtempSync(path.join(os.tmpdir(), "verify-")), live = []; let failed = 0;
  const done = i => fs.existsSync(path.join(tmp, i + ".done"));
  while (wait.length || live.length) {
    while (wait.length && live.length < Math.max(1, os.cpus().length)) { const i = wait.shift(), o = fs.openSync(path.join(tmp, i + ".json"), "w"); live.push({ i, at: Date.now() }); require("child_process").spawn(process.execPath, [__filename, String(DRAFTS), String(i), tmp], { stdio: ["ignore", o, "inherit"] }); fs.closeSync(o); }
    Atomics.wait(sab, 0, 0, 200);
    for (const x of live.slice()) { if (done(x.i)) live.splice(live.indexOf(x), 1); else if (Date.now() - x.at > 20 * 60000) { failed++; live.splice(live.indexOf(x), 1); } }
  }
  if (failed) throw new Error(failed + " draft simulations did not finish");
  SIMS.forEach((s, i) => { const x = JSON.parse(fs.readFileSync(path.join(tmp, i + ".done"), "utf8")); if (x.error) throw new Error(s[0] + ": " + x.error); sum[s[0]] = x.z; T.push(x.row); });
  fs.rmSync(tmp, { recursive: true, force: true });
} else {
const finish = o => { const f = path.join(process.argv[4], only + ".done"); fs.writeFileSync(f + "x", JSON.stringify(o)); fs.renameSync(f + "x", f); };
try { for (const [name, mode, f, strat] of [SIMS[only]]) {
  seed = 11; const at = place(f), z = { empty: 0, qb: 0, te: 0, oq: 0, ot: 0, r1: [], r2: [], by: {}, build: {}, early: 0, stack: 0, vol: 0, slots: [[], [], []] };
  for (let k = 0; k < DRAFTS; k++) {
    league(f, 0); S.draft[mode].strategy = strat; if (/off$/.test(name)) S.draft.redraft.chop = false;
    const R_ = w.DraftCoach.rounds(f), d = draft(mode, at(k), R_), pos = d.me.map(x => x.pos), n = p => pos.filter(x => x === p).length;
    z.empty += pos.length === R_ ? empty(pos, f) : 99; z.qb = Math.max(z.qb, n("QB")); z.te = Math.max(z.te, n("TE")); const q = pos.map((p, i) => p === "QB" ? i + 1 : 0).filter(Boolean); z.r1.push(q[0]); z.r2.push(q[1] || R_ + 1); z.slots[k % 3].push(q[0]);
    const b = ["QB", "RB", "WR", "TE"].map(n).join("-"); z.build[b] = (z.build[b] || 0) + 1;
    const riv = {}; d.all.filter(x => x.by !== "ME").forEach(x => { const s = app("snakeSlot")(x.pick, f.teams); (riv[s] = riv[s] || []).push(x.pos); }); Object.values(riv).forEach(l => { z.oq = Math.max(z.oq, l.filter(p => p === "QB").length); z.ot = Math.max(z.ot, l.filter(p => p === "TE").length); });
    const first = d.me.slice(0, slotsOf(f).length), byes = {}; first.forEach(x => { if (x.bye <= 9) byes[x.bye] = (byes[x.bye] || 0) + 1; }); z.early += first.filter(x => x.bye >= 4 && x.bye <= 6).length; z.stack += Math.max(0, ...Object.values(byes)); z.vol += first.reduce((s, x) => s + swing(x), 0) / first.length;
  }
  const avg = a => a.reduce((x, y) => x + y, 0) / a.length; z.q1 = avg(z.r1); z.q2 = avg(z.r2); z.q1max = Math.max(...z.r1); sum[name] = z;
  T.push([name, DRAFTS, z.empty, Object.entries(z.build).sort((a, b) => b[1] - a[1])[0][0], z.qb, z.te, z.q1.toFixed(1), z.q2 > w.DraftCoach.rounds(f) ? "none" : z.q2.toFixed(1), z.oq + " / " + z.ot]);
  finish({ z, row: T[0] });
} } catch (e) { finish({ error: String(e.stack || e) }); }
process.exit(0);
}
out.tables.drafts = T;
{
  const G = "4. Simulated drafts", all = Object.entries(sum), bad = all.filter(([, z]) => z.empty); ck(G, "No empty starting spots in any draft", !bad.length, bad.length ? bad.map(([n, z]) => n + ": " + z.empty).join(", ") : `${all.length * DRAFTS} drafts`);
  const hoard = all.filter(([n, z]) => z.te > 3 || (!/SF|superflex/.test(n) && z.qb > 3)); ck(G, "Never more than 3 TEs, or 3 QBs in 1-QB", !hoard.length, hoard.map(([n, z]) => `${n}: ${z.qb} QB, ${z.te} TE`).join(", "));
  const rh = all.filter(([n, z]) => z.ot > 3 || (!/SF|superflex/.test(n) && z.oq > 3)); ck(G, "Simulated opponents stay inside the same caps", !rh.length, rh.map(([n, z]) => `${n}: ${z.oq} QB, ${z.ot} TE`).join(", "));
  for (const n of ["Redraft superflex", "Redraft SF 8-team", "Dynasty SF 8-team", "Dynasty SF 10-team", "Dynasty SF 14-team", "Dynasty SF Win-Now", "Dynasty SF Struggle", "Dynasty SF Rebuild"]) ck(G, `${n}: coach takes its first QB in Round 1-2`, sum[n].q1max <= 2, `every draft; average round ${sum[n].q1.toFixed(1)}, latest ${sum[n].q1max}, second QB around Round ${sum[n].q2.toFixed(1)}`);
}

/* ==== Rookie mode ==== */
{
  const G = "5. Rookie mode", RT = []; let moved = 0;
  for (const [src, make, f] of [["Sleeper", sleeper, F("dynasty", 12, 0)], ["ESPN", espn, F("dynasty", 12, 1)]]) {
    const recs = {}, says = {}; let leak = 0, listed = 0, linear = 0, hid = { taxi: 0, ir: 0 }, treatedEmpty = 0, follow = 0, open = 0;
    for (const weak of ["RB", "WR", "QB", "TE"]) {
      league(f, 0); const lg = make(deal(ENG.valueLeague(app("valueSettings(null)")), 12, 22, weak)); if (src === "ESPN") lg.type = "dynasty"; league(f, 0, lg); S.draft.dynasty.kind = "rookie";
      const own = {}; lg.players.forEach(p => { own[p.key] = 1; if (hid[p.status] !== undefined) hid[p.status]++; }); const board = app('roomPool("dynasty")'); listed += board.length; leak += board.filter(p => own[app("draftKey")(p)]).length;
      app('renderDraftTab("dynasty")'); const h = page(), say = (h.match(/id="draft-need">([^<]*)/) || [])[1] || ""; says[weak] = say; if (/starting spots? open/.test(say)) treatedEmpty++;
      const rec = app("draftPlayer")(coachId()); recs[weak] = rec.pos; const D = app("teamDiagnosis(draftValues(), state.dynasty.league)").D.teams.find(t => t.mine);
      const plain = app('dynastyBoard(roomPool("dynasty"), state.draft.dynasty.strategy)').sort((a, b) => b.val - a.val)[0].p, up = p => { const l = app('dynastyBoard(roomPool("dynasty"), state.draft.dynasty.strategy)').sort((a, b) => b.val - a.val), s = l.map(x => ({ x, s: x.val * (D.weak.includes(x.p.pos) ? 1.15 : 1) })).sort((a, b) => b.s - a.s); return [l.findIndex(x => x.p.pos === p) + 1, s.findIndex(x => x.x.p.pos === p) + 1]; }, u = up(weak);
      if (plain.id !== rec.id) moved++; RT.push([src + (f.slots.SFLEX ? " SF" : " 1-QB"), weak, D.weak.join(", "), plain.pos, rec.pos, `#${u[0]} to #${u[1]}`]);
      const want = app('dynastyBoard(roomPool("dynasty"), state.draft.dynasty.strategy)').map(x => ({ x, s: x.val * (D.weak.includes(x.p.pos) ? 1.15 : 1) })).sort((a, b) => b.s - a.s)[0]; if (want.x.p.id === rec.id && say.includes(weak)) follow++;
      seed = 5; const d = draft("dynasty", 3, 4); linear += d.me.map(x => x.pick).join() === "3,15,27,39" ? 1 : 0; open += empty(lg.players.filter(p => p.team === "1").map(p => p.pos).concat(d.me.map(x => x.pos)), f);
    }
    ck(G, `${src}: every rostered player hidden, IR${src === "Sleeper" ? " and taxi" : ""} included`, !leak && listed > 100 && hid.ir > 0 && (src === "ESPN" || hid.taxi > 0), `${leak} leaked, ${hid.ir} IR${src === "Sleeper" ? " and " + hid.taxi + " taxi" : ""} checked`);
    ck(G, `${src}: same pick order every round (3, 15, 27, 39)`, linear === 4); ck(G, `${src}: coach names my real weak spot and leans toward it`, follow === 4 && !treatedEmpty, Object.entries(says).map(([k, v]) => k + " -> " + v.replace(/.*team: /, "")).join(" | "));
    out.tables.rookie = RT; ck(G, `${src}: synced lineup plus rookies has no empty spots`, !open); out.info["rookie" + src] = recs;
  }
}

ck("5. Rookie mode", "Team need changes the coach's first pick at least once", out.tables.rookie.some(x => x[3] !== x[4]), out.tables.rookie.filter(x => x[3] !== x[4]).length + " of 8 test teams");

/* ==== Chop ==== */
{
  const G = "6. Chop", a = sum["Chop 14-team"], b = sum["Chop, chop mode off"], C = w.ChopTools, x = o => C.draftAdjust(Object.assign({ pos: "WR", pts: 238, val: 50, bye: 11, status: "", vol: 0 }, o), { byes: o.byes || {}, puntWeek: 0, line: 170 }).val;
  out.tables.chop = [["Starters off in Weeks 4-6", b.early, a.early], ["Most starters sharing one early bye", b.stack, a.stack], ["Average extra weekly swing (%)", b.vol * 100, a.vol * 100]].map(r => [r[0], (r[1] / DRAFTS).toFixed(2), (r[2] / DRAFTS).toFixed(2)]);
  ck(G, "Same player scores lower with an early bye, a stacked bye, boom-or-bust weeks or an injury", x({ bye: 5 }) < 50 && x({ bye: 5, byes: { 5: 2 } }) < x({ bye: 5 }) && x({ vol: .06 }) < 50 && x({ vol: -.06 }) > 50 && x({ status: "IR" }) < x({ status: "Out" }) && x({ status: "Out" }) < 50);
  ck(G, "Chop drafts end up with fewer early byes than plain redraft", a.early < b.early, `${(b.early / DRAFTS).toFixed(2)} to ${(a.early / DRAFTS).toFixed(2)} starters`); ck(G, "Chop drafts end up with steadier starters", a.vol < b.vol, `${(b.vol * 100 / DRAFTS).toFixed(2)}% to ${(a.vol * 100 / DRAFTS).toFixed(2)}%`);
  const g = { full: [0, 0], short: [0, 0], late: [0, 0] }, ex = {}; seed = 3;
  for (let i = 0; i < 4000; i++) { const n = 1 + Math.floor(rnd() * 17), riv = Array.from({ length: n }, () => Math.floor(rnd() * 1000)), mine = 1 + Math.floor(rnd() * [999, 60, 9][i % 7 % 3]), edge = -4 + rnd() * 14, mood = ["safe", "even", "danger"][i % 3], l = C.bidTiers(riv, mine, edge, mood, false).list, k = riv.filter(x => x >= 25).length < 3 ? "late" : mine > Math.max(...riv) ? "full" : "short";
    g[k][1]++; // Fewer than four tiers is only allowed when there are not four useful bids to make
    if (!l.every((b, j) => b.bid >= 1 && b.bid <= mine && (!j || (b.bid > l[j - 1].bid && b.win > l[j - 1].win))) || (l.length < 4 && Math.min(mine, Math.max(...riv)) >= 12)) { g[k][0]++; const e = `rivals $${riv.slice(0, 5).join(", $")}${n > 5 ? "..." : ""}, mine $${mine}: ` + l.map(b => `$${b.bid} ${(b.win * 100).toFixed(0)}%`).join(" < "); if (!ex[k] || e.length < ex[k].length) ex[k] = e; } }
  [["full", "when I have the most FAAB"], ["short", "when a rival has more FAAB than me"], ["late", "with fewer than 3 rivals who have $25 or more"]].forEach(([k, say]) => ck(G, "Four FAAB bids strictly rise in dollars and win chance " + say, !g[k][0], `${g[k][0]} of ${g[k][1]} test leagues tie` + (ex[k] ? ". Example: " + ex[k] : "")));
}

/* ==== Tags: rename every player and see whether any tag moves ==== */
{
  const G = "7. Live tags"; w.__radar = radar.players; const V = ENG.valueLeague(lgOf(F("redraft", 12, 0), 0)), top = V.rows.slice().sort((a, b) => b.vorp3 - a.vorp3).slice(0, 260), team = {}; top.forEach((r, i) => { team[r.key] = i % 12 ? "OTHER" : "MINE"; });
  app('state.radar.players = window.__radar; state.cloudFeed.week = ' + radar.week); radar.players.forEach(p => { p.loc = team[p.id] || "FA"; });
  const grab = () => { league(F("redraft", 12, 0), 0); const live = app("liveTags()"), t = {}; Object.keys(live).forEach(k => { t[k] = live[k].t; }); const d = {}; for (const m of ["redraft", "dynasty"]) { const rk = app(`valueRanks("${m}")`); [1, 40, 90].forEach(pick => pool.forEach(p => { const g = app("draftTag")(pick, app("adpOf")(p, m), rk[p.id], true, 180); if (g) d[m + pick + p.sleeper_id] = g.match(/>(\w+)</)[1]; })); } return { live: t, draft: d }; };
  const one = grab(), real = radar.players.map(p => p.name), c = {}; Object.values(one.live).concat(Object.values(one.draft)).forEach(t => { c[t] = (c[t] || 0) + 1; }); const pn = pool.map(p => p.name);
  radar.players.forEach((p, i) => { p.name = "Player " + i; }); pool.forEach((p, i) => { p.name = "Drafted " + i; }); const two = grab(); radar.players.forEach((p, i) => { p.name = real[i]; }); pool.forEach((p, i) => { p.name = pn[i]; });
  ck(G, "Renaming every player changes no tag", JSON.stringify(one) === JSON.stringify(two), Object.entries(c).map(x => x.join(" ")).join(", ")); ck(G, "All four tags really appear", ["VALUE", "REACH", "BUY LOW", "CUT RISK"].every(t => c[t] > 0));
  const src = html.slice(html.indexOf("Recent form, role and schedule"), html.indexOf("Dynasty Grade and 3-Year VORP ----")) + fs.readFileSync(path.join(R, "js/chop.js"), "utf8"), hit = real.concat(pn).filter(n => src.includes(n)); ck(G, "No player names inside the tag or chop code", !hit.length && !/fpoe: -?\d|CUT_RISK|INSULATED/.test(html), hit.join(", "));
}
console.log(JSON.stringify(out));
