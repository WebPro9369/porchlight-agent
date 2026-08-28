"""How fast the learning finds a buyer's values, on simulated buyers whose values are known.

Prints the table in docs/learning.md. Run:  python scripts/measure_learning.py
"""

import math
import random
from statistics import median

from porchlight import decide
from porchlight.catalog import Catalog
from porchlight.decide import Place, Priorities
from porchlight.geo import Maps
from porchlight.learn import NOISE, Choice, learn, next_question
from porchlight.money import Assumptions

BUYERS, ROUNDS = 40, (5, 10, 15, 25)


def main():
    homes = [h for h in Catalog.load().homes if h.deal == "sale" and 300_000 < h.price < 800_000 and h.beds == 3]
    pool = decide.rank(homes, Priorities(places=(Place("Work", 30.27469, -97.74052, 5),)), Assumptions(), Maps())
    errors = {(kind, n): [] for kind in ("chosen", "random") for n in ROUNDS}
    covered = []
    for seed in range(BUYERS):
        rng = random.Random(seed)
        hour, yard = (
            math.exp(rng.uniform(math.log(8), math.log(80))),
            math.exp(rng.uniform(math.log(25), math.log(250))),
        )

        def cost(s, hour=hour, yard=yard):
            return s.monthly + s.hours * hour - s.home.sqft / 100 * 25 - yard * ("yard" in s.home.features)

        for kind in ("chosen", "random"):
            choices = []
            for n in range(1, max(ROUNDS) + 1):
                a, b = next_question(pool, choices) if kind == "chosen" else rng.sample(pool, 2)
                likes_a = rng.random() < 1 / (1 + math.exp(max(-50, min(50, (cost(a) - cost(b)) / NOISE))))
                choices.append(Choice.between(a, b) if likes_a else Choice.between(b, a))
                if n in ROUNDS:
                    found = learn(choices).get("hour")
                    errors[kind, n].append(math.exp(abs(math.log(found.value / hour))) - 1)
                    if kind == "chosen":
                        covered.append(found.low <= hour <= found.high)
    print("| Choices | Questions picked by the agent | Random pairs |\n|---|---|---|")
    for n in ROUNDS:
        print(f"| {n} | {median(errors['chosen', n]):.0%} | {median(errors['random', n]):.0%} |")
    print(f"\nThe 80% interval held the true value {sum(covered) / len(covered):.0%} of the time.")


if __name__ == "__main__":
    main()
