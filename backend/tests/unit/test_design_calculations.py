from backend.app.modules.designs.calculations import brokerage_fee, max_affordable_deposit, preparation_months


def test_brokerage_at_conversion_threshold_and_for_unverified_officetel():
    assert brokerage_fee(5_000_000, 400_000, ("APARTMENT",)) == 165_000
    assert brokerage_fee(10_000_000, 400_000, ("APARTMENT",)) == 200_000
    assert brokerage_fee(10_000_000, 600_000, ("APARTMENT", "OFFICETEL")) == 630_000


def test_deposit_limit_at_a_brokerage_tier_boundary():
    rent = 600_000
    cash = 40_300_000
    assert 39_999_999 + brokerage_fee(39_999_999, rent, ("APARTMENT",)) == cash - 1
    assert max_affordable_deposit(cash, rent, ("APARTMENT",)) == 40_000_000
    assert max_affordable_deposit(15_800_000, rent, ("APARTMENT",)) == 15_500_000


def test_preparation_months_distinguishes_missing_savings_zero_and_rounding():
    assert preparation_months(1_100_000, None) is None
    assert preparation_months(1_100_000, 0) is None
    assert preparation_months(0, 0) == 0
    assert preparation_months(1_100_000, 500_000) == 3
