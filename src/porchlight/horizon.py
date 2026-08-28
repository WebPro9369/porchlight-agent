"""Buying against renting, year by year.

Compares what each has cost in total by the end of a year, if you sold then. House prices can't be known, so the
answer is given for flat, slow and steady growth side by side, never as one forecast.
"""

from dataclasses import dataclass

from .money import CLOSING_COSTS, Assumptions, down_payment, ownership_cost, payment

SELLING_COSTS = 0.06  # share of the sale price
RENT_GROWTH = 0.03  # a year
RUNNING_GROWTH = 0.03  # tax, insurance, upkeep and HOA, a year
SAVINGS_RETURN = 0.04  # what the down payment could earn instead, a year
PRICE_GROWTH = {"flat": 0.0, "slow": 0.02, "steady": 0.04}
YEARS = 15


@dataclass(frozen=True)
class Horizon:
    rent: list[int]  # total cost by the end of each year
    buy: dict[str, list[int]]  # the same for each growth case
    break_even: dict[str, int | None]  # first year in which buying has cost less

    def as_dict(self) -> dict:
        return {"years": YEARS, "rent": self.rent, "buy": self.buy, "break_even": self.break_even,
                "price_growth": PRICE_GROWTH}  # fmt: skip


def balance(loan: float, rate: float, years: int, months: int) -> float:
    """What is still owed after some months of payments."""
    if months >= years * 12:
        return 0.0
    monthly = rate / 1200
    if monthly == 0:
        return loan * (1 - months / (years * 12))
    grown = (1 + monthly) ** months
    return loan * grown - payment(loan, rate, years) * (grown - 1) / monthly


def compare(price: float, hoa: float, upkeep: float, rent: float, a: Assumptions) -> Horizon:
    down = down_payment(price, a)
    loan = price - down
    upfront = down + price * CLOSING_COSTS
    parts = ownership_cost(price, a, upkeep)
    loan_payment = parts.pop("Loan payment")
    running = sum(parts.values()) + hoa

    rent_total, rents = 0.0, []
    for year in range(YEARS):
        rent_total += 12 * (rent + a.renters_insurance) * (1 + RENT_GROWTH) ** year
        rents.append(round(rent_total))

    buys = {}
    for case, growth in PRICE_GROWTH.items():
        paid, totals = 0.0, []
        for year in range(1, YEARS + 1):
            paid += 12 * ((loan_payment if year <= a.years else 0) + running * (1 + RUNNING_GROWTH) ** (year - 1))
            sale = price * (1 + growth) ** year * (1 - SELLING_COSTS)
            back = sale - balance(loan, a.rate, a.years, year * 12)
            missed = upfront * ((1 + SAVINGS_RETURN) ** year - 1)
            totals.append(round(upfront + paid + missed - back))
        buys[case] = totals
    even = {case: next((y for y, (b, r) in enumerate(zip(t, rents, strict=True), 1) if b < r), None)
            for case, t in buys.items()}  # fmt: skip
    return Horizon(rents, buys, even)


def notes() -> list[str]:
    return [
        f"Rent, tax, insurance and upkeep rise {RENT_GROWTH:.0%} a year. Selling costs {SELLING_COSTS:.0%} and closing"
        f" costs {CLOSING_COSTS:.0%}.",
        f"The down payment could otherwise earn {SAVINGS_RETURN:.0%} a year, which counts as a cost of buying.",
        "Price growth of 0%, 2% and 4% a year are examples, not forecasts. Tax deductions are left out.",
    ]
