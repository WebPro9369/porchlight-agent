"""Learn what someone values from the homes they pick over others.

Each choice says that one home was worth more to them than another. With the money, hours, features and
space of both known, a choice carries information about the prices they put on those things:

    P(pick A over B) = sigmoid((life cost of B - life cost of A) / NOISE)

The unknowns are what an hour, 100 sqft and each feature are worth in dollars a month. All are positive, so
they are fitted as logarithms, with a prior at the default values. The fit is the posterior mode and the
uncertainty comes from the curvature there (a Laplace approximation). See docs/learning.md.
"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from itertools import combinations

import numpy as np

from .catalog import FEATURES
from .decide import DEFAULT_HOUR, DEFAULT_WISH, Scored

HOUR, SPACE = "hour", "space"
DEFAULT_SPACE = 25.0  # dollars a month for 100 sqft
NOISE = 120.0  # dollars a month: how close two homes must be before the choice is a coin toss
SPREAD = 0.9  # prior standard deviation of the logarithm: roughly 0.3 to 3 times the default
SURE = 0.6  # an estimate is used once its uncertainty falls to this share of the prior's


@dataclass(frozen=True)
class Choice:
    """The chosen home minus the rejected one, as they stood when the choice was made."""

    chosen: str
    rejected: str
    money: float  # dollars a month
    hours: float  # travel hours a month
    space: float  # hundreds of sqft
    features: dict[str, int] = field(default_factory=dict)  # 1: only the chosen home has it, -1: only the other

    @classmethod
    def between(cls, chosen: Scored, rejected: Scored) -> "Choice":
        mine, theirs = set(chosen.home.features), set(rejected.home.features)
        return cls(
            chosen.home.id,
            rejected.home.id,
            chosen.monthly - rejected.monthly,
            round(chosen.hours - rejected.hours, 1),
            (chosen.home.sqft - rejected.home.sqft) / 100,
            {f: 1 for f in sorted(mine - theirs)} | {f: -1 for f in sorted(theirs - mine)},
        )

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Estimate:
    name: str  # "hour", "space" or a feature
    value: float  # dollars; a month, or an hour for "hour"
    low: float  # 80% interval
    high: float
    sure: bool


@dataclass(frozen=True)
class Learned:
    choices: int
    explained: int  # choices that the fitted values agree with
    estimates: tuple[Estimate, ...]

    def get(self, name: str) -> Estimate | None:
        return next((e for e in self.estimates if e.name == name), None)

    def sure(self) -> list[Estimate]:
        return [e for e in self.estimates if e.sure]

    def as_dict(self) -> dict:
        return asdict(self) | {"estimates": [asdict(e) for e in self.estimates]}


NAMES = (HOUR, SPACE, *FEATURES)
_PRIOR = np.log([DEFAULT_HOUR, DEFAULT_SPACE] + [DEFAULT_WISH] * len(FEATURES))
_PRECISION = np.eye(len(NAMES)) / SPREAD**2


def _row(choice: Choice) -> tuple[float, np.ndarray]:
    """The value gap as a constant plus one coefficient for each unknown."""
    weights = [-choice.hours, choice.space, *(choice.features.get(name, 0) for name in FEATURES)]
    return -choice.money, np.array(weights, dtype=float)


def _fit(choices: list[Choice]) -> tuple[np.ndarray, np.ndarray]:
    """Posterior mode and covariance of the log values."""
    rows = [_row(choice) for choice in choices]
    constant = np.array([c for c, _ in rows])
    weights = np.array([w for _, w in rows]).reshape(len(rows), len(NAMES))

    def loss(theta: np.ndarray) -> float:
        gap = (constant + weights @ np.exp(theta)) / NOISE
        return float(np.logaddexp(0, -gap).sum() + 0.5 * ((theta - _PRIOR) ** 2).sum() / SPREAD**2)

    def curvature(theta: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        slope = weights * np.exp(theta) / NOISE
        p = 1 / (1 + np.exp(-np.clip((constant + weights @ np.exp(theta)) / NOISE, -50, 50)))
        gradient = -slope.T @ (1 - p) + (theta - _PRIOR) / SPREAD**2
        # Expected information, which is always positive definite, unlike the exact second derivative.
        return gradient, slope.T @ (slope * (p * (1 - p))[:, None]) + _PRECISION

    theta = _PRIOR.copy()
    for _ in range(100):
        gradient, information = curvature(theta)
        step, size = np.linalg.solve(information, gradient), 1.0
        while size > 1e-6 and loss(theta - size * step) > loss(theta):
            size /= 2
        theta = theta - size * step
        if np.abs(size * step).max() < 1e-7:
            break
    return theta, np.linalg.inv(curvature(theta)[1])


def learn(choices: Iterable[Choice]) -> Learned:
    choices = list(choices)
    if not choices:
        return Learned(0, 0, ())
    theta, covariance = _fit(choices)
    values, spread = np.exp(theta), np.sqrt(np.diag(covariance))
    seen = [any(_row(c)[1][i] for c in choices) for i in range(len(NAMES))]
    estimates = tuple(
        Estimate(
            name,
            round(float(values[i]), 1),
            round(float(values[i] * np.exp(-1.28 * spread[i])), 1),
            round(float(values[i] * np.exp(1.28 * spread[i])), 1),
            bool(spread[i] <= SURE * SPREAD),
        )
        for i, name in enumerate(NAMES)
        if seen[i]
    )
    explained = sum(constant + weights @ values > 0 for constant, weights in map(_row, choices))
    return Learned(len(choices), int(explained), estimates)


def next_question(homes: list[Scored], choices: list[Choice]) -> tuple[Scored, Scored] | None:
    """The pair whose answer would teach the most.

    For a pair, that is how uncertain the answer is (p(1-p), highest at a coin toss) times how unsure we are of the
    values it depends on.
    """
    theta, covariance = _fit(choices) if choices else (_PRIOR, np.linalg.inv(_PRECISION))
    asked = {frozenset((c.chosen, c.rejected)) for c in choices}
    best, most = None, 0.0
    for a, b in combinations(homes, 2):
        if frozenset((a.home.id, b.home.id)) in asked:
            continue
        constant, weights = _row(Choice.between(a, b))
        slope = weights * np.exp(theta) / NOISE
        p = 1 / (1 + np.exp(-np.clip((constant + weights @ np.exp(theta)) / NOISE, -50, 50)))
        gain = float(p * (1 - p) * slope @ covariance @ slope)
        if gain > most:
            best, most = (a, b), gain
    return best


def describe(estimate: Estimate) -> str:
    unit = {HOUR: "an hour of your time", SPACE: "100 more sqft"}.get(estimate.name, estimate.name)
    per = "" if estimate.name == HOUR else " a month"
    return f"{unit} is worth about ${estimate.value:,.0f}{per} (likely ${estimate.low:,.0f} to ${estimate.high:,.0f})"
