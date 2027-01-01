"""Checks for the game-day update timer. Run: python tests/test_game_day.py"""
import contextlib, io, random, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import game_day as g

U = timezone.utc
SCHEDULE = """gameday,gametime
2026-12-31,20:15
2027-01-02,16:30
2027-01-02,20:00
2027-01-03,09:30
2027-01-03,13:00
2027-01-03,16:05
2027-01-03,16:25
2027-01-03,20:20
2027-01-04,20:15
2026-09-13,13:00
"""
kicks = g.kickoffs(SCHEDULE)
week = [k for k in kicks if k.year == 2027 or k.month == 12]


class Clock:
    def __init__(self, t): self.t = t
    def __call__(self): return self.t
    def sleep(self, s): self.t += timedelta(seconds=s)


def simulate(delay, drop=0.0, fail=0.0, seed=0):
    """A whole week of runs, started late like GitHub does, one at a time. Returns the times of successful updates."""
    rng, done = random.Random(seed), []
    state = {"updated": datetime(2026, 12, 29, 20, 45, tzinfo=U)}
    t, starts = datetime(2026, 12, 30, 1, 7, tzinfo=U), []
    while t < datetime(2027, 1, 5, 6, tzinfo=U):
        if rng.random() >= drop:
            starts.append(t + timedelta(minutes=delay(rng)))
        t += timedelta(hours=3)
    free = datetime(2026, 12, 29, tzinfo=U)
    for s in sorted(starts):
        c = Clock(max(s, free))
        if not (g.due(kicks, c()) or g.missed(kicks, c(), state["updated"])):
            continue
        def refresh():
            c.sleep(240)
            if rng.random() < fail:
                return False
            state["updated"] = c(); done.append(c()); return True
        begin = c()
        with contextlib.redirect_stdout(io.StringIO()):
            g.work(kicks, c, c.sleep, refresh, lambda: state["updated"])
        assert c() - begin < timedelta(minutes=350), "a job ran past GitHub's limit"
        free = c()
    return done


def covered(done, minutes):
    return [any(k - timedelta(minutes=minutes) <= d < k for d in done) for k in week]


def check(name, ok):
    print(("ok    " if ok else "FAIL  ") + name)
    if not ok:
        sys.exit(1)


check("kickoffs are turned into UTC, with daylight saving", kicks[0] == datetime(2026, 9, 13, 17, 0, tzinfo=U) and week[0] == datetime(2027, 1, 1, 1, 15, tzinfo=U))
check("no game soon: nothing to do", not g.due(kicks, datetime(2026, 12, 30, 12, tzinfo=U)) and not g.missed(kicks, datetime(2026, 12, 30, 12, tzinfo=U), datetime(2026, 12, 29, tzinfo=U)))
check("Thursday night gets updates 80 and 25 minutes before", g.due(kicks, datetime(2026, 12, 31, 21, tzinfo=U)) == [datetime(2026, 12, 31, 23, 55, tzinfo=U), datetime(2027, 1, 1, 0, 50, tzinfo=U)])
check("a late start with an update missed catches up at once", g.missed(kicks, datetime(2027, 1, 1, 0, 10, tzinfo=U), datetime(2026, 12, 29, 20, 45, tzinfo=U)))
check("no catch-up once the game has started", not g.missed(kicks, datetime(2027, 1, 1, 1, 20, tzinfo=U), datetime(2026, 12, 29, 20, 45, tzinfo=U)))
on_time = simulate(lambda r: 0)
check("on time: every kickoff updated in its last 30 minutes", all(covered(on_time, 30)))
late = [simulate(lambda r: r.uniform(120, 480), seed=i) for i in range(300)]
hits = [x for d in late for x in covered(d, 90)]
check(f"starts 2 to 8 hours late: {100 * sum(hits) / len(hits):.1f}% of kickoffs updated in the last 90 minutes", sum(hits) / len(hits) > 0.97)
bad = [simulate(lambda r: r.uniform(120, 480), drop=0.25, fail=0.1, seed=i) for i in range(300)]
hits = [x for d in bad for x in covered(d, 90)]
check(f"late, a quarter of runs dropped and 1 in 10 updates failing: {100 * sum(hits) / len(hits):.1f}%", sum(hits) / len(hits) > 0.9)
print("All game-day timer checks passed.")
