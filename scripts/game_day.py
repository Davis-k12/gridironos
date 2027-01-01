#!/usr/bin/env python3
"""
Game-day updates that do not depend on GitHub starting on time.

GitHub often starts scheduled jobs 2 to 8 hours late. So this job is started every 3 hours, works out from the real
NFL schedule when the next update is due, waits for that moment itself, then refreshes the data and locks the calls.
Every kickoff gets two updates: 80 minutes before (just after inactives come out) and 25 minutes before.
If no update is due before this job's time runs out, it stops right away.

  python scripts/game_day.py --check     say whether there is anything to do (used by the workflow)
  python scripts/game_day.py             wait, refresh, lock, save; repeat until the time is used up
"""
from __future__ import annotations
import argparse, csv, io, json, os, subprocess, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
RADAR = ROOT / "data" / "weekly_radar.json"
GAMES = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
BEFORE = (80, 25)        # minutes before each kickoff
BUDGET = 320             # minutes one job may run (GitHub stops a job at 360)
SAME = 12                # updates this many minutes apart or less are done once, at the earlier time
STALE = 180              # with a game coming up, refresh at once if the data is older than this many minutes


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def kickoffs(text: str | None = None) -> list[datetime]:
    """Every kickoff from the schedule. Falls back to the kickoffs saved with this week's data."""
    try:
        if text is None:
            with urllib.request.urlopen(GAMES, timeout=40) as r:
                text = r.read().decode("utf-8")
        out = set()
        for g in csv.DictReader(io.StringIO(text)):
            if g.get("gameday") and g.get("gametime"):
                t = datetime.strptime(f"{g['gameday']} {g['gametime']}", "%Y-%m-%d %H:%M")
                out.add(t.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc))
        if out:
            return sorted(out)
        raise ValueError("the schedule is empty")
    except Exception as exc:
        print(f"Warning: schedule unavailable ({exc}); using the kickoffs saved with this week's data")
        players = json.loads(RADAR.read_text())["players"]
        return sorted({datetime.fromisoformat(p["kick"].replace("Z", "+00:00")) for p in players if p.get("kick")})


def due(kicks: list[datetime], start: datetime, budget: int = BUDGET) -> list[datetime]:
    """Update times from `start` until the job's time runs out, skipping near-duplicates."""
    end, out = start + timedelta(minutes=budget), []
    for t in sorted({k - timedelta(minutes=m) for k in kicks for m in BEFORE}):
        if start <= t <= end and (not out or t - out[-1] > timedelta(minutes=SAME)):
            out.append(t)
    return out


def missed(kicks: list[datetime], now: datetime, updated: datetime) -> bool:
    """True when a game is close and its last due update did not happen, or the data is simply old."""
    soon = [k for k in kicks if now < k <= now + timedelta(minutes=BUDGET)]
    late = any(updated < k - timedelta(minutes=m) <= now for k in soon for m in BEFORE)
    return late or (bool(soon) and now - updated > timedelta(minutes=STALE))


def last_update() -> datetime:
    try:
        return datetime.fromisoformat(json.loads(RADAR.read_text())["updated_utc"].replace("Z", "+00:00"))
    except Exception:
        return datetime(2000, 1, 1, tzinfo=timezone.utc)


def run(*cmd: str) -> bool:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=ROOT).returncode == 0


def save() -> bool:
    """Commit and push the data. If something else was pushed meanwhile, put this on top of it."""
    run("git", "add", "data/")
    if subprocess.run(["git", "diff", "--staged", "--quiet"], cwd=ROOT).returncode == 0:
        print("No data changes to save.")
        return True
    if not run("git", "commit", "-m", "chore(data): game-day NFL radar refresh"):
        return False
    for _ in range(3):
        if run("git", "push"):
            return True
        run("git", "pull", "--rebase", "-X", "theirs")
    return False


def update() -> bool:
    run("git", "pull", "--ff-only")
    tag = "pregame_" + datetime.now(ZoneInfo("America/New_York")).strftime("%a_%H%M").lower()
    return run(sys.executable, "scripts/build_weekly_radar.py", "--lock-snapshot", "--snapshot-tag", tag) and save()


def work(kicks, clock=now_utc, sleep=time.sleep, refresh=update, updated=last_update, budget=BUDGET) -> bool:
    start, ok = clock(), True
    plan = due(kicks, start, budget)
    print("Planned updates (UTC):", ", ".join(t.strftime("%a %H:%M") for t in plan) or "none", flush=True)
    if missed(kicks, start, updated()):
        print("Catching up now.", flush=True)
        ok = refresh()
    for t in plan:
        wait = (t - clock()).total_seconds()
        if wait < -SAME * 60:
            continue                                  # the catch-up just covered this one
        if wait > 0:
            print(f"Waiting {wait / 60:.0f} minutes, until {t:%a %H:%M} UTC.", flush=True)
            sleep(wait)
        if not refresh():
            print(f"Update due {t:%a %H:%M} UTC failed; trying once more.", flush=True)
            ok = refresh() and ok
    return ok


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    kicks = kickoffs()
    if a.check:
        now = now_utc()
        go = bool(due(kicks, now)) or missed(kicks, now, last_update())
        print("There is a game coming up." if go else "No game soon. Nothing to do.")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"go={'true' if go else 'false'}\n")
        return 0
    return 0 if work(kicks) else 1


if __name__ == "__main__":
    sys.exit(main())
