import math
import random

import pytest

from porchlight import decide
from porchlight.decide import Place, Priorities
from porchlight.learn import NOISE, Choice, learn, next_question
from porchlight.money import Assumptions

WORK = Place("Work", 30.27469, -97.74052, 5)


@pytest.fixture(scope="module")
def pool(catalog, maps):
    homes = [h for h in catalog.homes if h.deal == "sale" and 300_000 < h.price < 800_000 and h.beds == 3]
    return decide.rank(homes, Priorities(places=(WORK,)), Assumptions(), maps)


class Buyer:
    """Picks homes by hidden values, with the same noise the model assumes."""

    def __init__(self, hour, yard, seed):
        self.hour, self.yard, self.rng = hour, yard, random.Random(seed)

    def cost(self, s):
        return (
            s.monthly + s.hours * self.hour + (0 if "yard" in s.home.features else self.yard) - s.home.sqft / 100 * 25
        )

    def pick(self, a, b):
        p = 1 / (1 + math.exp(max(-50, min(50, (self.cost(a) - self.cost(b)) / NOISE))))
        return Choice.between(a, b) if self.rng.random() < p else Choice.between(b, a)


def interview(pool, buyer, rounds, chooser):
    choices = []
    for _ in range(rounds):
        choices.append(buyer.pick(*chooser(pool, choices)))
    return learn(choices)


def error(learned, buyer):
    return abs(math.log(learned.get("hour").value / buyer.hour))


@pytest.mark.parametrize("hour", [8, 20, 60])
def test_finds_what_an_hour_is_worth(pool, hour):
    errors = [error(interview(pool, b, 15, next_question), b) for b in (Buyer(hour, 80, s) for s in range(12))]
    assert sorted(errors)[6] < math.log(1.6)  # The typical buyer is placed within 60% after 15 choices.


def test_chosen_questions_teach_more_than_random_ones(pool):
    def at_random(homes, choices):
        return random.Random(len(choices) * 31 + 7).sample(homes, 2)

    def total(chooser):
        return sum(error(interview(pool, b, 10, chooser), b) for b in (Buyer(70, 80, s) for s in range(12)))

    assert total(next_question) < total(at_random)


def test_choices_move_the_estimate_the_right_way(pool):
    near = min(pool, key=lambda s: s.hours)
    far = next(s for s in pool if s.hours > near.hours + 10 and s.monthly < near.monthly)
    pays_for_time = learn([Choice.between(near, far)] * 3).get("hour")
    saves_money = learn([Choice.between(far, near)] * 3).get("hour")
    assert pays_for_time.value > saves_money.value


def test_unseen_features_are_not_guessed(pool):
    learned = learn([Choice.between(pool[0], pool[1])])
    differ = set(pool[0].home.features) ^ set(pool[1].home.features)
    assert {e.name for e in learned.estimates} - {"hour", "space"} == differ


def test_no_choices_teach_nothing():
    assert learn([]).estimates == ()


def test_one_choice_is_not_enough_to_be_sure(pool):
    assert learn([Choice.between(pool[0], pool[1])]).sure() == []


def test_a_pair_is_never_asked_twice(pool):
    choices = []
    for _ in range(12):
        a, b = next_question(pool, choices)
        choices.append(Choice.between(a, b))
    assert len({frozenset((c.chosen, c.rejected)) for c in choices}) == 12
