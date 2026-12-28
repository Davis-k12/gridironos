"""Trade fairness: total value, starting lineup impact, and the cost of extra roster spots."""
from . import config as C

SLOT_POS = {"QB": "QB", "RB": "RB", "WR": "WR", "TE": "TE", "FLEX": "RB WR TE", "WRRB": "RB WR", "REC": "WR TE", "SUPER_FLEX": "QB RB WR TE"}
ORDER = ["QB", "RB", "WR", "TE", "WRRB", "REC", "FLEX", "SUPER_FLEX"]


def lineup_value(roster, starters):
    """Best legal lineup each season, added up over three seasons (points above waivers)."""
    total = 0.0
    for y in range(3):
        left = sorted(roster, key=lambda r: -r["years"][y]["vorp"])
        for slot in ORDER:
            for _ in range(int(starters.get(slot, 0))):
                r = next((r for r in left if r["pos"] in SLOT_POS[slot].split()), None)
                if r: total += r["years"][y]["vorp"]; left.remove(r)
    return total


def spot_cost(rows, lg):
    """What one roster spot is worth: the average player on the last 10% of rostered spots."""
    n = lg["teams"] * (sum(lg["starters"].values()) + lg["bench"])
    v = sorted((r["vorp3"] for r in rows), reverse=True)[int(n * .9):int(n)]
    return sum(v) / len(v) if v else 0.0


def evaluate(a_gives, b_gives, lg, spot, a_roster=None, b_roster=None, a_picks=0.0, b_picks=0.0):
    """a_gives/b_gives: player rows. a_picks/b_picks: pick VORP each side sends."""
    va, vb = sum(r["vorp3"] for r in a_gives) + a_picks, sum(r["vorp3"] for r in b_gives) + b_picks
    extra = len(b_gives) - len(a_gives)                      # + means A takes on extra bodies

    def side(gives, gets, roster, more):
        if roster is None: return more * spot if more > 0 else 0.0, None
        ids = {r["key"] for r in gives}; after = [r for r in roster if r["key"] not in ids] + gets
        cut = 0.0
        for _ in range(max(0, more)):                        # someone has to be dropped
            w = min(after, key=lambda r: r["vorp3"]); after.remove(w); cut += max(spot, w["vorp3"])
        return cut, lineup_value(after, lg["starters"]) - lineup_value(roster, lg["starters"])

    pa, la = side(a_gives, b_gives, a_roster, extra); pb, lb = side(b_gives, a_gives, b_roster, -extra)
    na, nb = vb - va - pa, va - vb - pb
    if la is not None and lb is not None:
        m = C.TRADE_MIX; na = m["value"] * na + m["lineup"] * la; nb = m["value"] * nb + m["lineup"] * lb
    edge = (na - nb) / 2; gap = abs(edge) / max(va, vb, 1)
    return {"a_sends": va, "b_sends": vb, "a_spot_penalty": pa, "b_spot_penalty": pb, "a_lineup": la, "b_lineup": lb,
            "edge_a": edge, "gap": gap, "verdict": "Fair" if gap <= C.FAIR_GAP else ("Favors A" if edge > 0 else "Favors B")}
