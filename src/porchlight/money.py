"""Mortgage, affordability and the full monthly cost of a home.

Every assumption lives in `Assumptions` and goes out with the answer, so nobody has to guess
what a number includes.
"""

from dataclasses import asdict, dataclass, field

from .catalog import Home, load_json

WEEKS_PER_MONTH = 52 / 12


def current_rates() -> dict:
    return load_json("rates.json")


@dataclass(frozen=True)
class Assumptions:
    rate: float = field(default_factory=lambda: current_rates()["rates"]["30"])  # percent a year
    years: int = 30
    down_payment: int | None = None  # dollars; when None, down_percent applies
    down_percent: float = 20.0
    property_tax: float = 2.12  # percent of price: 2026 rates inside Austin and Austin ISD
    insurance: float = 0.7  # percent of price a year
    mortgage_insurance: float = 0.6  # percent of the loan a year, under 20% down
    upkeep_house: float = 1.0  # percent of price a year
    upkeep_shared: float = 0.4  # condos, where the HOA covers the building
    utilities_per_sqft: float = 0.13  # dollars a month
    renters_insurance: int = 18  # dollars a month
    cost_per_mile: float = 0.76  # IRS business rate, July to December 2026

    def as_dict(self) -> dict:
        return asdict(self)

    def notes(self, deal: str = "sale") -> list[str]:
        if deal == "rent":
            return [f"Utilities ${self.utilities_per_sqft:.2f} per sqft and renters insurance"
                    f" ${self.renters_insurance} a month are assumptions."]  # fmt: skip
        return [
            f"{self.rate:g}% fixed for {self.years} years.",
            f"Property tax {self.property_tax:g}% of price, the 2026 total inside Austin and Austin ISD."
            " Other towns differ, and a homestead exemption would lower it.",
            f"Home insurance {self.insurance:g}% of price a year, upkeep {self.upkeep_house:g}%"
            f" ({self.upkeep_shared:g}% for condos), utilities ${self.utilities_per_sqft:.2f} per sqft a month:"
            " assumptions, so check them for a specific home.",
        ]


def payment(loan: float, rate: float, years: int) -> float:
    """Monthly principal and interest."""
    if loan <= 0:
        return 0.0
    months, monthly = years * 12, rate / 1200
    if monthly == 0:
        return loan / months
    return loan * monthly / (1 - (1 + monthly) ** -months)


def down_payment(price: float, a: Assumptions) -> float:
    return min(price, a.down_payment if a.down_payment is not None else price * a.down_percent / 100)


def housing_cost(home: Home, a: Assumptions) -> dict[str, int]:
    """Monthly cost by part, before travel."""
    utilities = home.sqft * a.utilities_per_sqft * (0.8 if "solar panels" in home.features else 1)
    if home.deal == "rent":
        parts = {"Rent": home.price, "Renters insurance": a.renters_insurance, "Utilities": utilities}
    else:
        upkeep = a.upkeep_shared if home.kind == "condo" else a.upkeep_house
        parts = ownership_cost(home.price, a, upkeep=upkeep) | {"HOA": home.hoa, "Utilities": utilities}
    return {name: round(value) for name, value in parts.items() if round(value)}


def ownership_cost(price: float, a: Assumptions, upkeep: float | None = None) -> dict[str, float]:
    down = down_payment(price, a)
    loan = price - down
    parts = {
        "Loan payment": payment(loan, a.rate, a.years),
        "Property tax": price * a.property_tax / 1200,
        "Home insurance": price * a.insurance / 1200,
    }
    if loan and down < price * 0.2 - 0.5:
        parts["Mortgage insurance"] = loan * a.mortgage_insurance / 1200
    if upkeep:
        parts["Upkeep"] = price * upkeep / 1200
    return parts


CLOSING_COSTS = 0.03
COMFORTABLE = (0.28, 0.36)  # share of gross income: housing alone, housing plus debts
STRETCH = (0.31, 0.43)


@dataclass(frozen=True)
class Affordability:
    comfortable_price: int
    stretch_price: int
    comfortable_payment: int
    stretch_payment: int
    limit: str  # what holds the comfortable price down: "income", "debts" or "savings"
    cash_needed: int
    down_payment: int


def affordability(income: float, monthly_debts: float, savings: float, a: Assumptions) -> Affordability:
    """What someone can pay, from yearly gross income, monthly debt payments and savings."""

    def solve(shares: tuple[float, float]) -> tuple[int, int, str]:
        month = income / 12
        housing, total = month * shares[0], month * shares[1] - monthly_debts
        budget = max(0.0, min(housing, total))

        def fits(price: float) -> bool:
            down = savings - price * CLOSING_COSTS
            if down < price * 0.03:  # the least that common loans accept
                return False
            return sum(ownership_cost(price, _with_down(a, down)).values()) <= budget

        low, high = 0.0, 20_000_000.0
        for _ in range(60):
            middle = (low + high) / 2
            low, high = (middle, high) if fits(middle) else (low, middle)
        price = int(low // 1000 * 1000)
        if savings - price * CLOSING_COSTS < price * 0.03 + 2000:
            limit = "savings"
        else:
            limit = "debts" if total < housing else "income"
        return price, round(budget), limit

    price, budget, limit = solve(COMFORTABLE)
    stretch_price, stretch_budget, _ = solve(STRETCH)
    closing = price * CLOSING_COSTS
    down = min(price, max(0, savings - closing))
    return Affordability(price, stretch_price, budget, stretch_budget, limit, round(down + closing), round(down))


def _with_down(a: Assumptions, down: float) -> Assumptions:
    return Assumptions(**(a.as_dict() | {"down_payment": round(down)}))
