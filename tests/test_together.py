from porchlight import decide
from porchlight.decide import Place, Priorities
from porchlight.money import Assumptions
from porchlight.together import explain, fairest, rank_together

NORTH = Priorities(places=(Place("Dell", 30.48621, -97.67108, 5),), hour_value=30)
SOUTH = Priorities(places=(Place("Airport", 30.19349, -97.66501, 5),), hour_value=30)
A = Assumptions()


def homes(catalog):
    return [h for h in catalog.homes if h.deal == "sale" and h.beds == 3]


def test_the_total_counts_money_once(catalog, maps):
    for row in rank_together(homes(catalog), (NORTH, SOUTH), A, maps):
        mine = decide.score(row.home, NORTH, A, maps)
        theirs = decide.score(row.home, SOUTH, A, maps)
        housing = mine.monthly - mine.parts["Driving"]
        both = housing + mine.parts["Driving"] + theirs.parts["Driving"] + (mine.hours + theirs.hours) * 30
        assert abs(row.total - both) <= 1


def test_someone_has_no_regret_at_their_favorite(catalog, maps):
    rows = rank_together(homes(catalog), (NORTH, SOUTH), A, maps)
    assert min(r.regret[0] for r in rows) == 0 and min(r.regret[1] for r in rows) == 0
    assert all(min(r.regret) >= 0 for r in rows)


def test_fairest_is_never_worse_for_the_worse_off(catalog, maps):
    rows = rank_together(homes(catalog), (NORTH, SOUTH), A, maps)
    pick = fairest(rows)
    assert all(max(pick.regret) <= max(r.regret) for r in rows)
    assert "Ana" in explain(pick, ("Ana", "Ben")) or "suits you both" in explain(pick, ("Ana", "Ben"))


def test_two_people_alike_agree_with_one(catalog, maps):
    rows = rank_together(homes(catalog), (NORTH, NORTH), A, maps)
    assert all(r.regret[0] == r.regret[1] for r in rows)
