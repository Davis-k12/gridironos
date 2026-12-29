/**
 * Cloudflare Pages Function: /api/telemetry
 * Strict Zero-PII Player-Stats-Only Ingestion Endpoint.
 *
 * SECURITY & PRIVACY ENFORCEMENT:
 * - Strictly allowlists ONLY NFL player-level stat fields.
 * - Drops/ignores any emails, usernames, league IDs, roster names, IPs, or cookies.
 * - Writes sanitized rows to Supabase public.player_telemetry via server-side env vars.
 */

const CORS_HEADERS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type",
};

const VALID_POS = new Set(["QB", "RB", "WR", "TE"]);

function clampNum(val, min, max) {
  const n = Number(val);
  if (!Number.isFinite(n)) return null;
  return Math.max(min, Math.min(max, Math.round(n * 100) / 100));
}

function cleanStr(val, maxLen) {
  return String(val || "")
    .replace(/[^a-zA-Z0-9 .'\-_]/g, "")
    .trim()
    .slice(0, maxLen);
}

export async function onRequestOptions() {
  return new Response(null, { status: 204, headers: CORS_HEADERS });
}

export async function onRequestPost(context) {
  const { request, env } = context;

  try {
    const body = await request.json();
    const rawObs = Array.isArray(body.observations)
      ? body.observations
      : Array.isArray(body.players)
      ? body.players
      : [];

    if (rawObs.length === 0) {
      return new Response(JSON.stringify({ ok: false, error: "No player observations provided" }), {
        status: 400,
        headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
      });
    }

    const season = clampNum(body.season ?? 2026, 2020, 2035);
    const week = clampNum(body.week ?? 16, 1, 22);
    const engineVersion = cleanStr(body.engine_version || "breakout-2", 16);
    const scoringPreset = cleanStr(body.scoring_preset || "Custom", 32);

    // STRICT ALLOWLIST: Only NFL player stats survive this loop. Zero user/league fields!
    const sanitizedRows = [];
    for (const item of rawObs.slice(0, 120)) {
      const pos = cleanStr(item.pos, 4).toUpperCase();
      const playerName = cleanStr(item.player_name || item.name, 48);
      if (!playerName || !VALID_POS.has(pos)) continue;

      sanitizedRows.push({
        season,
        week,
        engine_version: engineVersion,
        scoring_preset: scoringPreset,
        player_name: playerName,
        pos,
        team: cleanStr(item.team, 4).toUpperCase(),
        opp: cleanStr(item.opp, 4).toUpperCase(),
        v31_score: clampNum(item.breakout_odds, 0, 99.9),   // the database column keeps its first name; it holds the breakout odds
        proj_floor: clampNum(item.proj_floor ?? item.floor, 0, 100),
        proj_mean: clampNum(item.proj_mean ?? item.mean, 0, 120),
        proj_ceil: clampNum(item.proj_ceil ?? item.ceil, 0, 150),
        actual_pts: clampNum(item.actual_pts ?? item.actual, -10, 120),
      });
    }

    if (sanitizedRows.length === 0) {
      return new Response(JSON.stringify({ ok: false, error: "Zero valid player stat rows after sanitization" }), {
        status: 400,
        headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
      });
    }

    const sbUrl = (env.SUPABASE_URL || "")
      .trim()
      .replace(/\/+$/, "")
      .replace(/\/rest\/v1$/i, "");
    const sbKey = (env.SUPABASE_SERVICE_ROLE_KEY || "").trim();

    if (!sbUrl || !sbKey) {
      return new Response(
        JSON.stringify({
          ok: true,
          mode: "dry_run_no_supabase_env",
          sanitized_count: sanitizedRows.length,
        }),
        { status: 200, headers: { ...CORS_HEADERS, "Content-Type": "application/json" } }
      );
    }

    // New sb_secret_... keys are NOT JWTs and must ONLY be sent via the apikey header.
    const sbHeaders = {
      apikey: sbKey,
      "Content-Type": "application/json",
      "User-Agent": "GridironOS-Telemetry/6.1",
      Prefer: "return=minimal",
    };
    if (!sbKey.startsWith("sb_")) {
      sbHeaders["Authorization"] = `Bearer ${sbKey}`;
    }

    const resp = await fetch(`${sbUrl}/rest/v1/player_telemetry`, {
      method: "POST",
      headers: sbHeaders,
      body: JSON.stringify(sanitizedRows),
    });

    if (!resp.ok) {
      const errTxt = await resp.text();
      return new Response(JSON.stringify({ ok: false, error: "Database insert failed", detail: errTxt.slice(0, 160) }), {
        status: 502,
        headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
      });
    }

    return new Response(
      JSON.stringify({ ok: true, stored_player_stats: sanitizedRows.length, pii_collected: false }),
      { status: 201, headers: { ...CORS_HEADERS, "Content-Type": "application/json" } }
    );
  } catch (err) {
    return new Response(JSON.stringify({ ok: false, error: "Invalid JSON payload" }), {
      status: 400,
      headers: { ...CORS_HEADERS, "Content-Type": "application/json" },
    });
  }
}
