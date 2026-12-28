#!/usr/bin/env python3
"""
One record per player, with his Sleeper, ESPN, nflverse (gsis) and Pro Football Reference IDs.

nflverse is the source of truth for names, birth dates and draft picks. Sleeper players are attached in this order:
  1. an ID that links them directly
  2. the same name and position, when only one player fits and his age agrees
  3. otherwise the player goes on a review list. Nobody is guessed.

Writes data/player_ids.json and data/player_history.json. A failure here never stops the weekly radar.
"""

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DATA = Path(__file__).resolve().parent.parent / "data"
SKILL = ["QB", "RB", "WR", "TE"]
KEEP_SEASONS = 3      # players seen in this many recent seasons stay in the file
HISTORY_SEASONS = 4
TEAM_FIX = {"LAR": "LA", "JAC": "JAX", "WSH": "WAS", "OAK": "LV", "SD": "LAC", "STL": "LA"}

ID_COLUMNS = ["key", "gsis", "pfr", "sleeper", "espn", "name", "pos", "team", "born", "draft_year", "round", "pick", "how"]
HISTORY_COLUMNS = ["season", "games", "ppr", "ppg", "touches", "targets", "snap_pct"]


def name_key(name: Any) -> str:
    s = re.sub(r"[^a-z ]", "", str(name or "").lower().replace("-", " "))
    s = re.sub(r"\s+(jr|sr|ii|iii|iv|v)$", "", s.strip())
    return s.replace(" ", "")


def clean_id(x: Any) -> Optional[str]:
    """IDs arrive as '123', '123.0', ' 00-001' or NaN depending on the source."""
    s = str(x if x is not None else "").strip()
    if not s or s.lower() in ("nan", "none", "null", "<na>"):
        return None
    return s[:-2] if s.endswith(".0") else s


def age_on(born: Optional[str], today: dt.date) -> Optional[int]:
    try:
        b = dt.date.fromisoformat(str(born)[:10])
    except ValueError:
        return None
    return today.year - b.year - ((today.month, today.day) < (b.month, b.day))


def match_sleeper(nfl: Dict[str, Dict[str, Any]], sleeper: Dict[str, Dict[str, Any]], direct: Dict[str, str],
                  today: dt.date) -> Tuple[Dict[str, Tuple[str, str]], List[Dict[str, Any]]]:
    """Returns {sleeper_id: (gsis_id, how)} and the review list."""
    by_name: Dict[Tuple[str, str], List[str]] = {}
    for g, p in nfl.items():
        by_name.setdefault((name_key(p["name"]), p["pos"]), []).append(g)

    out: Dict[str, Tuple[str, str]] = {}
    taken: Dict[str, str] = {}
    review: List[Dict[str, Any]] = []
    flagged = set()

    def flag(sid: str, why: str, options: List[str]) -> None:
        s = sleeper[sid]
        flagged.add(sid)
        if s.get("t", "FA") != "FA":  # only players who are on an NFL team are worth a look
            review.append({"sleeper": sid, "name": s["n"], "pos": s["p"], "team": s["t"], "why": why, "options": options})

    def claim(sid: str, g: str, how: str) -> None:
        if g in taken:
            flag(sid, "two Sleeper players point to the same person", [g])
        else:
            out[sid] = (g, how); taken[g] = sid

    # On-team players go first, so a retired duplicate can't take a current player's record
    order = sorted((k for k, v in sleeper.items() if v.get("p") in SKILL), key=lambda k: (sleeper[k].get("t", "FA") == "FA", k))
    for sid in order:
        s = sleeper[sid]
        for g in (direct.get(sid), clean_id(s.get("g"))):
            if g and g in nfl:
                claim(sid, g, "id"); break
    for sid in order:
        if sid in out or sid in flagged:
            continue
        s = sleeper[sid]
        fits = [g for g in by_name.get((name_key(s["n"]), s["p"]), []) if g not in taken]
        if not fits:
            if s.get("t", "FA") != "FA":
                flag(sid, "not in the NFL data yet", [])
            continue
        def agrees(g: str) -> Optional[bool]:
            a, b = s.get("a"), age_on(nfl[g]["born"], today)
            return None if a is None or b is None else abs(int(a) - b) <= 1
        ok = [g for g in fits if agrees(g)]
        unknown = [g for g in fits if agrees(g) is None]
        if len(ok) == 1:
            claim(sid, ok[0], "name")
        elif not ok and len(fits) == 1 and unknown and TEAM_FIX.get(s.get("t"), s.get("t")) == nfl[fits[0]]["team"]:
            claim(sid, fits[0], "name")  # no age to check, but he is on the same team
        else:
            flag(sid, "more than one player fits" if len(fits) > 1 else "the ages do not agree" if not unknown else "no age or team to confirm him", fits)
    return out, review


def load_nfl(season: int) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    import nflreadpy as nfl
    import pandas as pd

    p = nfl.load_players().to_pandas()
    p["position"] = p["position"].replace("FB", "RB")  # Sleeper lists fullbacks as running backs
    p = p[p["gsis_id"].notna() & p["position"].isin(SKILL)]
    r = nfl.load_rosters(seasons=list(range(season - 6, season + 1))).to_pandas()
    r["position"] = r["position"].replace("FB", "RB")
    r = r[r["gsis_id"].notna() & r["position"].isin(SKILL)].sort_values("season")
    val = lambda x: None if x is None or (not isinstance(x, str) and pd.isna(x)) else x
    whole = lambda x: None if val(x) is None else int(float(x))
    out: Dict[str, Dict[str, Any]] = {}
    for x in p.to_dict("records"):
        out[x["gsis_id"]] = {"name": x["display_name"], "pos": x["position"], "team": val(x["latest_team"]), "born": val(x["birth_date"]) and str(x["birth_date"])[:10],
                             "pfr": clean_id(x["pfr_id"]), "espn": clean_id(x["espn_id"]), "last": whole(x["last_season"]) or 0,
                             "dy": whole(x["draft_year"]), "dr": whole(x["draft_round"]), "dp": whole(x["draft_pick"])}
    direct: Dict[str, str] = {}
    for x in r.to_dict("records"):  # oldest first, so the newest season wins
        g = x["gsis_id"]
        e = out.setdefault(g, {"name": x["full_name"], "pos": x["position"], "team": None, "born": None, "pfr": None, "espn": None,
                               "last": 0, "dy": None, "dr": None, "dp": None})
        e["team"] = val(x["team"]) or e["team"]; e["last"] = max(e["last"], int(x["season"])); e["pos"] = x["position"]
        e["born"] = e["born"] or (val(x["birth_date"]) and str(x["birth_date"])[:10])
        e["pfr"] = e["pfr"] or clean_id(x["pfr_id"]); e["espn"] = e["espn"] or clean_id(x["espn_id"])
        s = clean_id(x["sleeper_id"])
        if s:
            direct[s] = g
    try:  # extra crosswalk, only a bonus
        for x in nfl.load_ff_playerids().to_pandas()[["sleeper_id", "gsis_id"]].dropna().to_dict("records"):
            direct.setdefault(clean_id(x["sleeper_id"]) or "", clean_id(x["gsis_id"]) or "")
    except Exception as exc:
        print(f"Extra ID table unavailable, carrying on without it ({str(exc)[:90]})")
    direct.pop("", None)
    # Two players can't share an ESPN or PFR ID. Drop it from both rather than pick one.
    for field in ("espn", "pfr"):
        seen: Dict[str, List[str]] = {}
        for g, e in out.items():
            if e[field]:
                seen.setdefault(e[field], []).append(g)
        for ids in seen.values():
            if len(ids) > 1:
                for g in ids:
                    out[g][field] = None
    return out, direct


def load_history(season: int, keep: set, pfr_to_gsis: Dict[str, str]) -> Dict[str, List[List[Any]]]:
    import nflreadpy as nfl
    import pandas as pd

    years = list(range(season - HISTORY_SEASONS + 1, season + 1))
    s = nfl.load_player_stats(seasons=years, summary_level="week").to_pandas()
    s = s[(s["season_type"] == "REG") & s["player_id"].isin(keep)].copy()
    s["touches"] = s["carries"].fillna(0) + s["receptions"].fillna(0)
    a = s.groupby(["player_id", "season"]).agg(games=("week", "nunique"), ppr=("fantasy_points_ppr", "sum"), touches=("touches", "sum"),
                                               targets=("targets", "sum")).reset_index()
    n = nfl.load_snap_counts(seasons=years).to_pandas()
    n = n[(n["game_type"] == "REG") & (n["offense_snaps"] > 0)].copy()
    n["player_id"] = n["pfr_player_id"].map(pfr_to_gsis)
    a = a.merge(n.dropna(subset=["player_id"]).groupby(["player_id", "season"], as_index=False)["offense_pct"].mean(), on=["player_id", "season"], how="left")
    out: Dict[str, List[List[Any]]] = {}
    for x in a.sort_values(["player_id", "season"]).to_dict("records"):
        out.setdefault(x["player_id"], []).append([int(x["season"]), int(x["games"]), round(float(x["ppr"]), 1), round(float(x["ppr"]) / max(1, x["games"]), 1),
                                                   int(x["touches"]), int(x["targets"] or 0), None if pd.isna(x["offense_pct"]) else round(float(x["offense_pct"]) * 100)])
    return out


def save_if_changed(path: Path, body: Dict[str, Any]) -> bool:
    """The date only moves when something else did, so GitHub isn't filled with empty updates."""
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8")); old.pop("updated_utc", None)
            if old == json.loads(json.dumps(body)):
                return False
        except ValueError:
            pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **body}, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    tmp.replace(path)
    return True


def build(season: int, today: Optional[dt.date] = None) -> Dict[str, Any]:
    today = today or dt.date.today()
    sleeper = json.loads((DATA / "sleeper_players_min.json").read_text(encoding="utf-8"))["players"]
    sleeper = {k: v for k, v in sleeper.items() if v.get("n") != "Duplicate Player"}  # Sleeper's own placeholder
    nfl, direct = load_nfl(season)
    matched, review = match_sleeper(nfl, sleeper, direct, today)
    sid_of = {g: (sid, how) for sid, (g, how) in matched.items()}

    rows: List[List[Any]] = []
    for g, e in nfl.items():
        sid, how = sid_of.get(g, (None, None))
        if e["last"] < season - KEEP_SEASONS + 1 and not (sid and sleeper[sid].get("t", "FA") != "FA"):
            continue
        rows.append([g, g, e["pfr"], sid, e["espn"], e["name"], e["pos"], e["team"], e["born"], e["dy"], e["dr"], e["dp"], how])
    # Sleeper players nflverse doesn't know yet (new rookies) still get a record, keyed by Sleeper until nflverse catches up
    for sid, s in sleeper.items():
        if sid not in matched and s.get("p") in SKILL and s.get("t", "FA") != "FA":
            rows.append(["sleeper:" + sid, None, None, sid, clean_id(s.get("e")), s["n"], s["p"], TEAM_FIX.get(s["t"], s["t"]), None, None, None, None, "review"])
    rows.sort(key=lambda r: r[0])

    for col in (0, 1, 2, 3, 4):  # the promise this file makes: nobody appears twice
        seen: Dict[str, int] = {}
        for r in rows:
            if r[col] is not None:
                seen[r[col]] = seen.get(r[col], 0) + 1
        twice = [k for k, v in seen.items() if v > 1]
        if twice and col == 4:
            for r in rows:  # a Sleeper-only record may repeat an ESPN ID nflverse already has
                if r[1] is None and r[4] in twice:
                    r[4] = None
        elif twice:
            raise RuntimeError(f"Duplicate {ID_COLUMNS[col]}: {twice[:5]}")

    review.sort(key=lambda x: (x["name"], x["sleeper"]))
    ids_changed = save_if_changed(DATA / "player_ids.json", {"season": season, "columns": ID_COLUMNS, "players": rows, "review": review})
    keep = {r[1] for r in rows if r[1]}
    hist = load_history(season, keep, {e["pfr"]: g for g, e in nfl.items() if e["pfr"]})
    hist_changed = save_if_changed(DATA / "player_history.json", {"season": season, "columns": HISTORY_COLUMNS, "players": hist})
    on = [k for k, v in sleeper.items() if v.get("p") in SKILL and v.get("t", "FA") != "FA"]
    out = {"players": len(rows), "on_team": len(on), "by_id": sum(matched.get(k, ("", ""))[1] == "id" for k in on),
           "by_name": sum(matched.get(k, ("", ""))[1] == "name" for k in on), "review": len(review), "history": len(hist), "changed": [ids_changed, hist_changed]}
    print(f"Player IDs: {out}")
    return out


if __name__ == "__main__":
    import nflreadpy
    build(nflreadpy.get_current_season())
