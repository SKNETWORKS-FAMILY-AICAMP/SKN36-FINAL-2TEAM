import pytest

from backend.app.modules.designs.condition_extraction import extract_conditions


def test_explicit_region_and_amounts_are_extracted_without_filling_unknowns():
    result = extract_conditions("희망지역은 신림동이나 관악구, 보증금 1억 2000만 원, 월세는 아직 몰라요.")
    assert result.region_names == ["신림동", "관악구"]
    assert result.deposit_won == 120_000_000
    assert result.monthly_rent_won is None
    assert "monthly_rent_won" in result.missing_fields


def test_ranges_and_conflicting_or_excluded_conditions_stay_unresolved():
    result = extract_conditions("희망 지역은 강남구 말고, 월세 50만 원~70만 원, 보증금 1000만원, 보증금 2000만원.")
    assert result.region_names == []
    assert result.monthly_rent_won is None and result.deposit_won is None


@pytest.mark.parametrize("rent", [
    "월세 50만 원은 안 되고", "월세 50만원도 안돼요", "월세 50만 원까지는 안 돼요",
    "월세 50만 원은 너무 비싸요", "월세 50만 원은 가능하지 않아요", "월세 50만 원은 부담스러워요",
    "월세 50만 원대", "월세 50만원 정도", "월세 50만 원 안팎", "월세 50만 원이나 60만 원",
    "월세 50만 원대였으면 해요",
])
def test_rejected_or_approximate_rent_keeps_only_the_clear_deposit(rent):
    result = extract_conditions(f"{rent}, 보증금 최대 1000만 원.")
    assert result.monthly_rent_won is None and result.deposit_won == 10_000_000
    assert "monthly_rent_won" in result.missing_fields
    assert "deposit_won" not in result.missing_fields


def test_only_the_explicit_replacement_and_upper_limit_are_extracted():
    result = extract_conditions("월세 50만 원은 안 되고 월세는 45만 원 이하, 보증금 최대 1000만 원.")
    assert result.monthly_rent_won == 450_000 and result.deposit_won == 10_000_000
    denied_deposit = extract_conditions("보증금 1억 원대, 월세는 50만 원을 넘으면 안 돼요.")
    assert denied_deposit.monthly_rent_won == 500_000
    assert denied_deposit.deposit_won is None and "deposit_won" in denied_deposit.missing_fields
