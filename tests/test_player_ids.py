"""python tests/test_player_ids.py : player matching rules, no internet needed"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from build_player_ids import clean_id, match_sleeper, name_key  # noqa: E402

T = dt.date(2026, 12, 27)
N = lambda name, pos="WR", born=None, team=None: {"name": name, "pos": pos, "born": born, "team": team}
S = lambda n, p="WR", t="KC", a=None, **k: {"n": n, "p": p, "t": t, "a": a, **k}
nfl = {"g1": N("Marvin Harrison", born="1972-08-25"), "g2": N("Marvin Harrison Jr.", born="2002-08-11", team="HOU"), "g3": N("New Guy", "RB", "2004-01-01", "KC"),
       "g4": N("No Birthday", "TE", None, "LA"), "g5": N("Direct Guy", "QB", "2000-01-01", "NYJ")}


def run(s, direct=None):
    m, r = match_sleeper(nfl, s, direct or {}, T)
    return {k: v for k, v in m.items()}, {x["name"]: x["why"] for x in r}


assert name_key("Amon-Ra St. Brown") == name_key("Amon Ra St Brown") and name_key("Kenneth Walker III") == "kennethwalker"
assert clean_id("123.0") == "123" and clean_id(float("nan")) is None and clean_id(" 00-1 ") == "00-1"
assert run({"1": S("Marvin Harrison Jr.", a=24)})[0] == {"1": ("g2", "name")}                       # son, not father
assert run({"1": S("Marvin Harrison Jr.")}) == ({}, {"Marvin Harrison Jr.": "more than one player fits"})  # no age: ask
assert run({"1": S("New Guy", "RB", a=33)}) == ({}, {"New Guy": "the ages do not agree"})
assert run({"1": S("No Birthday", "TE", "LAR", 25)})[0] == {"1": ("g4", "name")}                    # team settles it
assert run({"1": S("No Birthday", "TE", "SF", 25)})[0] == {}
assert run({"1": S("Whatever", "QB")}, {"1": "g5"})[0] == {"1": ("g5", "id")}                        # an ID beats a name
assert run({"1": S("Whatever", "QB", g="g5")})[0] == {"1": ("g5", "id")}
m, why = run({"1": S("A", "QB"), "2": S("B", "QB")}, {"1": "g5", "2": "g5"})
assert len(m) == 1 and "two Sleeper players" in list(why.values())[0]                                # nobody twice
assert run({"1": S("Retired", t="FA")}) == ({}, {})                                                  # free agents don't clog the list
print("player ID rules: all passed")
