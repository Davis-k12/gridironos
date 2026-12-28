"""Writes data/dynasty_values.json: the inputs, weights and settings behind every Dynasty Grade and 3-Year VORP.

The app does the last step itself, because grades depend on each league's scoring, lineup and size.
    python scripts/build_dynasty_values.py --show     prints the math for the top players in a 12-team PPR league
"""
import argparse
import datetime as dt
import json
from pathlib import Path

from dynasty import config as C, engine as E
from dynasty.data import load, snapshot

OUT = Path(__file__).resolve().parents[1] / "data" / "dynasty_values.json"
FIT = Path(__file__).with_name("dynasty") / "fit.json"


def out_now():
    """Players on a reserve or suspended list (Sleeper's status). One missed week doesn't count: this is about the season."""
    try:
        d = json.loads((OUT.parent / "sleeper_players_min.json").read_text())["players"]; ids = json.loads((OUT.parent / "player_ids.json").read_text())
    except (OSError, ValueError, KeyError): return set()
    k, s = ids["columns"].index("key"), ids["columns"].index("sleeper"); bad = {"IR", "PUP", "SUS", "NFI", "DNR", "COV"}
    gone = lambda v: (v.get("s") or "").upper() in bad
    return {r[k] for r in ids["players"] if r[s] and gone(d.get(str(r[s]), {}))}


def pack(q, now, out=()):
    s = {str(y): [r["g"], round(r["snap"], 3), round(r["share"], 3), [round(r.get(k, 0), 1) for k in E.STATS], [round(r["exp"].get(k, 0), 1) for k in E.STATS]]
         for y, r in q["seasons"].items() if now - 2 <= y <= now}
    return [q["key"], q["name"], q["pos"], q["age"], q["pick"], q["draft_year"], q["cap"], q["years_left"], int(q["rookie_deal"]), s, int(q["key"] in out)]


def unpack(row):
    q = dict(zip(["key", "name", "pos", "age", "pick", "draft_year", "cap", "years_left", "rookie_deal"], row))
    q["seasons"] = {int(y): dict(zip(E.STATS, v[3]), g=v[0], snap=v[1], share=v[2], exp=dict(zip(E.STATS, v[4]))) for y, v in row[9].items()}
    q["out"] = bool(row[10]) if len(row) > 10 else False
    return q


def build(season):
    raw = load(range(season - 3, season + 1))
    now = season if raw["week"] >= 10 else season - 1        # early in a season, last year still says more
    fit = json.loads(FIT.read_text())
    gone = out_now()
    players = [pack(q, now, gone) for q in snapshot(raw, now)]
    if len(players) < 400: raise RuntimeError(f"only {len(players)} players came back")
    body = {"season": now, "stats": E.STATS, "config": C.export(), "fit": fit, "players": players}
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    old.pop("updated_utc", None)
    if json.loads(json.dumps(body)) == old: return print("Dynasty values: no change")
    OUT.write_text(json.dumps({"updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **body}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {OUT.name}: {len(players)} players, {OUT.stat().st_size // 1024} KB")


def show(n=25):
    d = json.loads(OUT.read_text()); rows, _ = E.value_all([unpack(r) for r in d["players"]], C.LEAGUE, d["season"], d["fit"])
    for r in sorted(rows, key=lambda r: -r["vorp3"])[:n]:
        c, w = r["parts"], C.WEIGHTS
        print(f"{r['name']:<22}{r['pos']}  grade {int(r['grade'])}  VORP {r['vorp3']:.0f}  = " + " + ".join(f"{w[k]:.2f}x{c[k]:.0f} {k}" for k in w) + f" = {r['composite']:.1f}")
        print("    " + "  ".join(f"yr{i}: {y['ppg']:.1f} ppg x {y['games']:.1f} g -> {y['vorp']:.0f}" for i, y in enumerate(r["years"], 1)))


if __name__ == "__main__":
    a = argparse.ArgumentParser(); a.add_argument("--season", type=int, default=2026); a.add_argument("--show", action="store_true"); o = a.parse_args()
    build(o.season)
    if o.show: show()
