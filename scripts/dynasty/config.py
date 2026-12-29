"""Every number you can tune lives here. Change it, rerun, see the effect."""
POS = ["QB", "RB", "WR", "TE"]

# The blend. Must add to 1.
WEIGHTS = {"production": 0.40, "opportunity": 0.30, "capital": 0.05, "age": 0.25}

# Production: how much each of the last three seasons counts (newest first), times games played.
SEASON_WEIGHTS = [0.60, 0.28, 0.12]
PRIOR_GAMES = 6          # few games -> lean on what the draft slot implies until about this many

# Opportunity: three usage measures, so no single one can take over.
OPP_WEIGHTS = {"expected_points": 0.50, "snap_share": 0.30, "team_share": 0.20}

# Draft capital fades as a contract replaces it. Security = years left on the deal.
DRAFT_FADE = [1.0, 1.0, 1.0, 0.8, 0.6, 0.4]      # by seasons completed; last value repeats
CONTRACT_BASE, CONTRACT_SECURITY = 0.6, 0.4

# Gradual age curves: (first peak age, last peak age, climb per year, decline per year)
AGE = {"QB": (27, 31, 0.05, 0.030), "RB": (24, 26, 0.05, 0.070),
       "WR": (25, 28, 0.05, 0.045), "TE": (27, 31, 0.05, 0.045)}
AGE_FLOOR = 0.35

# Half of bench spots hold stashes, so waivers are a little better than "last player rostered".
BENCH_HELD = 0.5

# Durability: share of the production score that depends on games played (0 = ignore missed games)
DURABILITY = 0.5
# Young first-round QBs: the most missed games can take off the production score (0.02 = 2%)
YOUNG_QB = {"under_age": 26, "max_pick": 32, "most_lost": 0.02}
EARNED = 0.8             # rookie deals: how much a proven role stands in for a second contract
# Superflex leagues hold nearly every starting QB, so the QB waiver line sits deeper than at other positions
SUPERFLEX_QB_HELD = 0.9
FLEX_MIX = {"FLEX": {"RB": .42, "WR": .48, "TE": .10}, "WRRB": {"RB": .5, "WR": .5},
            "REC": {"WR": .75, "TE": .25}, "SUPER_FLEX": {"QB": .85, "RB": .05, "WR": .08, "TE": .02}}
# TE premium: how much of a flex spot tight ends fill, by extra points per TE catch (straight line in between).
# A bonus per TE first down counts as half a catch bonus, since about half of catches move the chains.
FLEX_TE_PREMIUM = [(0, .10), (.5, .20), (1.0, .25)]

# Trades
PICK_DISCOUNT = 0.88      # per year you have to wait
TRADE_MIX = {"value": 0.5, "lineup": 0.5}
FAIR_GAP = 0.10

# Team diagnosis. This-season points = half real points, half what the usage was worth, nudged by last year.
NOW = {"actual": 0.425, "expected": 0.425, "last_year": 0.15, "steady_games": 2}
# How far from the league average (in standard deviations of the lineup) each class starts
CLASSES = [(0.9, "Title Favorite"), (0.2, "Playoff Contender"), (-0.7, "Middle-of-the-Pack"), (-99, "Rebuild")]
TIMELINE_GAP = 0.35       # a lineup this far ahead of (behind) the long-term value = win-now (building)
NEED_GAP = 3              # grade points above or below the league average that count as a strength or a need
DEPTH_GAP = 30            # bench VORP above the league average that counts as extra depth to trade from
VALUE_GAP = 0.15          # raw value has to be this close as well, so neither manager feels fleeced
LINEUP_FLOOR = -50        # most 3-year starting points either side may give up in a trade idea (about 1 a week)
# Trade ideas: the best player sent must bring back one worth at least this share of him
CENTERPIECE = 0.60
MIN_VORP = 40             # no throw-ins
MIN_GRADE = 70            # ...by either measure
STAR_TAX = 0.05           # whoever gives up the best player must come out ahead by this share of his value

# Grade bands: (grade, label)
BANDS = [(95, "Cornerstone Elite"), (85, "Weekly Starter"), (75, "Solid Flex/Upside"),
         (65, "Bench Stash"), (0, "Waiver Clog")]

PPR = {"pass_yd": .04, "pass_td": 4, "int": -2, "pass_2pt": 2, "rush_yd": .1, "rush_td": 6, "rush_2pt": 2,
       "rec": 1, "rec_yd": .1, "rec_td": 6, "rec_2pt": 2, "fum_lost": -2}
LEAGUE = {"teams": 12, "starters": {"QB": 1, "RB": 2, "WR": 2, "TE": 1, "FLEX": 2}, "bench": 14, "scoring": PPR}
ROOKIE_SPREAD = 1.9       # rookies are less certain than veterans, which gives late picks real upside


def export():
    """The same settings, handed to the app so both sides always agree."""
    names = ["WEIGHTS", "SEASON_WEIGHTS", "PRIOR_GAMES", "DURABILITY", "EARNED", "OPP_WEIGHTS", "DRAFT_FADE", "CONTRACT_BASE",
             "CONTRACT_SECURITY", "AGE", "AGE_FLOOR", "BENCH_HELD", "SUPERFLEX_QB_HELD", "YOUNG_QB", "FLEX_MIX", "FLEX_TE_PREMIUM", "PICK_DISCOUNT", "TRADE_MIX", "FAIR_GAP", "BANDS", "ROOKIE_SPREAD",
             "NOW", "CLASSES", "TIMELINE_GAP", "NEED_GAP", "DEPTH_GAP", "LINEUP_FLOOR", "VALUE_GAP", "CENTERPIECE", "MIN_VORP", "MIN_GRADE", "STAR_TAX"]
    return {n: globals()[n] for n in names}
