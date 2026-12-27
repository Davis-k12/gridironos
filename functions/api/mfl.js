/**
 * Cloudflare Pages Function: /api/mfl?leagueId=12345&season=2026
 * Reads a public MyFantasyLeague league (settings, scoring rules, rosters).
 * MFL doesn't allow browsers to call its API directly, so this passes the request through.
 *
 * ZERO-PII GUARANTEE: nothing is logged or stored, and no logins are accepted.
 */

const HEADERS = { "Content-Type": "application/json", "Cache-Control": "no-store" };
const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: HEADERS });
const list = (x) => (Array.isArray(x) ? x : x ? [x] : []);

export async function onRequestGet({ request }) {
  const url = new URL(request.url);
  const leagueId = (url.searchParams.get("leagueId") || "").replace(/[^0-9]/g, "");
  const season = (url.searchParams.get("season") || "2026").replace(/[^0-9]/g, "").slice(0, 4);
  if (!leagueId) return reply({ error: "Missing numeric leagueId" }, 400);

  const get = async (type, extra = "") => {
    const res = await fetch(
      `https://api.myfantasyleague.com/${season}/export?TYPE=${type}&L=${leagueId}&JSON=1${extra}`,
      { headers: { Accept: "application/json", "User-Agent": "GridironOS-Proxy/6.1" } }
    );
    if (!res.ok) throw new Error(`MFL returned HTTP ${res.status}`);
    const data = await res.json();
    if (data.error) throw new Error("MFL: " + (data.error.$t || data.error));
    return data;
  };

  try {
    const [lg, rules, rosters] = await Promise.all([get("league"), get("rules"), get("rosters")]);
    const franchises = list(rosters.rosters && rosters.rosters.franchise);
    const ids = [...new Set(franchises.flatMap((f) => list(f.player).map((p) => p.id)))];

    const players = [];
    for (let i = 0; i < ids.length; i += 200) {
      const page = await get("players", "&PLAYERS=" + ids.slice(i, i + 200).join(","));
      players.push(...list(page.players && page.players.player).map((p) => ({ id: p.id, name: p.name })));
    }

    const { name, franchises: teams, starters, keeperType } = lg.league;
    return reply({
      league: {
        name,
        starters,
        keeperType,
        // Team names only: owner names and emails are dropped
        franchises: { count: teams.count, franchise: list(teams.franchise).map((f) => ({ id: f.id, name: f.name })) },
      },
      rules: rules.rules,
      rosters: franchises,
      players,
    });
  } catch (err) {
    return reply({ error: err.message + ". Private MFL leagues aren't supported yet." }, 502);
  }
}
