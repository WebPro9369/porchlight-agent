import pytest

from porchlight.money import Assumptions, affordability, housing_cost, ownership_cost, payment


def test_payment_matches_a_known_loan():
    assert payment(300_000, 6, 30) == pytest.approx(1798.65, abs=0.01)
    assert payment(120_000, 0, 10) == 1000
    assert payment(0, 6, 30) == 0


def test_mortgage_insurance_only_under_twenty_percent():
    assert "Mortgage insurance" in ownership_cost(400_000, Assumptions(down_percent=10))
    assert "Mortgage insurance" not in ownership_cost(400_000, Assumptions(down_percent=20))


def test_paying_cash_leaves_no_loan():
    parts = ownership_cost(400_000, Assumptions(down_payment=900_000))
    assert parts["Loan payment"] == 0
    assert "Mortgage insurance" not in parts


def test_rent_has_no_ownership_costs(catalog):
    home = next(h for h in catalog.homes if h.deal == "rent")
    assert set(housing_cost(home, Assumptions())) == {"Rent", "Renters insurance", "Utilities"}


def test_affordability_stays_inside_the_budget():
    a = Assumptions(rate=7)
    found = affordability(150_000, 400, 120_000, a)
    cost = sum(ownership_cost(found.comfortable_price, Assumptions(rate=7, down_payment=found.down_payment)).values())
    assert cost <= found.comfortable_payment + 1
    assert cost > found.comfortable_payment * 0.98
    assert found.cash_needed <= 120_000
    assert found.stretch_price > found.comfortable_price


@pytest.mark.parametrize(
    ("income", "debts", "savings", "limit"),
    [(150_000, 0, 120_000, "income"), (150_000, 3000, 120_000, "debts"), (400_000, 0, 20_000, "savings")],
)
def test_affordability_names_what_holds_it_back(income, debts, savings, limit):
    assert affordability(income, debts, savings, Assumptions()).limit == limit


def test_debts_can_rule_out_a_purchase():
    assert affordability(40_000, 5000, 50_000, Assumptions()).comfortable_price == 0
