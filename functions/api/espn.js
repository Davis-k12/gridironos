/**
 * Cloudflare Pages Function: /api/espn
 * Proxies ESPN Fantasy Football v3 API requests so public AND private leagues
 * work cleanly without browser CORS blocks.
 *
 * ZERO-PII GUARANTEE:
 * - espn_s2 and SWID cookies are forwarded ephemerally to ESPN in-memory ONLY.
 * - Zero cookies, user names, emails, or league IDs are logged or stored.
 */

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-ESPN-S2, X-ESPN-SWID",
};

export async function onRequestOptions() {
  return new Response(null, { status: 204, headers: CORS_HEADERS });
}

export async function onRequest(context) {
  const { request } = context;

  try {
    let leagueId = "";
    let season = "2026";
    let espnS2 = request.headers.get("X-ESPN-S2") || "";
    let swid = request.headers.get("X-ESPN-SWID") || "";

    if (request.method === "POST") {
      const body = await request.json();
      leagueId = String(body.leagueId || "").replace(/[^0-9]/g, "");
      season = String(body.season || "2026").replace(/[^0-9]/g, "");
      espnS2 = body.espn_s2 || espnS2;
      swid = body.swid || swid;
    } else {
      const url = new URL(request.url);
      leagueId = String(url.searchParams.get("leagueId") || "").replace(/[^0-9]/g, "");
      season = String(url.searchParams.get("season") || "2026").replace(/[^0-9]/g, "");
    }

    if (!leagueId) {
      return new Response(JSON.stringify({ error: "Missing numeric leagueId" }), {
        status: 400,
        headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
      });
    }

    const espnUrl =
      `https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/${season}` +
      `/segments/0/leagues/${leagueId}?view=mTeam&view=mRoster&view=mSettings&view=mMatchup`;

    const fetchHeaders = {
      Accept: "application/json",
      "User-Agent": "GridironOS-Proxy/6.1",
    };

    if (espnS2 && swid) {
      const cleanSwid = swid.startsWith("{") ? swid : `{${swid}}`;
      fetchHeaders["Cookie"] = `espn_s2=${espnS2}; SWID=${cleanSwid}`;
    }

    const upstream = await fetch(espnUrl, { headers: fetchHeaders });
    const text = await upstream.text();

    if (!upstream.ok) {
      return new Response(
        JSON.stringify({
          error: `ESPN returned HTTP ${upstream.status}`,
          hint: upstream.status === 401
            ? "Private league detected — check your espn_s2 and SWID cookies."
            : "Verify League ID and Season year.",
        }),
        {
          status: upstream.status,
          headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
        }
      );
    }

    return new Response(text, {
      status: 200,
      headers: {
        ...CORS_HEADERS,
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
      },
    });
  } catch (err) {
    return new Response(JSON.stringify({ error: "ESPN proxy request failed" }), {
      status: 500,
      headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
    });
  }
}
