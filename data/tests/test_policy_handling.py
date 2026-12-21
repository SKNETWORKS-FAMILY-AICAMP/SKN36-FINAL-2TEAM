"""청년정책·대출 전처리와 핸들링을 가상 정책으로 확인한다."""

import json
from decimal import Decimal

import pytest

from data.common.manifest import read_json
from data.common.validation import read_records
from data.handling.policy import handle_loan_products as loans
from data.handling.policy import handle_youth_policy as youth
from data.handling.policy import run_policy_handling as runner
from data.preprocessing import preprocess_youth_policies as preprocessing

LOAN = {"type": "loan", "max_krw": 100, "max_krw_under25_single": 80, "max_ltv_pct": 80, "min_rate_pct": 1.0,
        "rate_pct_by_annual_income": [{"max_krw": 1, "rate": 2.2}, {"max_krw": 2, "rate": 3.3}],
        "term_years": 2, "max_term_years": 10}
SUBSIDY = {"type": "loan_interest_subsidy", "loan_max_krw": 200, "loan_max_ratio_pct": 90, "loan_rate": "가상지수 + 1%p",
           "subsidy_pct": 2.0, "max_subsidy_pct": 3.0, "min_borrower_rate_pct": 1.0, "max_total_years": 8}
BOTH = {"type": "loan", "deposit_loan_max_krw": 45, "deposit_loan_rate_pct": 1.3, "deposit_loan_max_ratio_pct": 70,
        "rent_loan_max_krw": 12, "rent_loan_monthly_max_krw": 5,
        "rent_loan_rate_pct": [{"rate": 0.0}, {"rate": 1.0}], "term_months": 25}


def policy(key, *, region="전국", check=False, benefit=None, parent=None, period=None, **extra):
    return {
        "fhi_policy_id": key, "policy_name": f"가상 정책 {key}", "agency": "가상 기관", "region_scope": region,
        "domain_type": "가상", "target_groups": ["청년"], "raw_eligibility_text": "가상 자격", "raw_benefit_text": "가상 혜택",
        "raw_application_period": "미확인", "raw_application_method": "온라인", "source_url": "https://example.com/a",
        "apply_url_verified": "https://example.com/b (설명)", "official_apply_url_3cha": None,
        "discrepancies_caught": [], "human_check_flags": ["금액 확인"] if check else [], "needs_human_check": check,
        "mvp_tier": "core", "application_period": period or {"type": "rolling", "start": None, "end": None},
        "rule_struct": {
            "schema": "v1", "coverage": "full", "unresolved": [], "exclusions": {}, "age": {"min": 19, "max": 34},
            "tracks": [{"id": "default", "housing": [{"kind": "deposit", "max_krw": 300}]}],
            "benefit": benefit or {"type": "cash_monthly"}, **({"inherits_from": parent} if parent else {}),
        }, **extra,
    }


def save(root, policies):
    path = root / preprocessing.RAW
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"metadata": {"version": "v-test", "total_policies": len(policies)},
                                "policies": policies}, ensure_ascii=False), encoding="utf-8")


def confirm(root, *entries, version=None, placements=()):
    path = root / runner.CONFIRMATIONS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"source_version": version, "confirmed": list(entries),
                                "placements": list(placements)}), encoding="utf-8")


@pytest.fixture
def root(tmp_path):
    save(tmp_path, [
        policy("A"), policy("B", check=True, benefit=LOAN), policy("C", benefit={"type": "guarantee"}, parent="B"),
        policy("D", region="서울특별시", benefit=SUBSIDY), policy("E", region="경기도"),
    ])
    confirm(tmp_path)
    return tmp_path


def cleaned(root, policies):
    save(root, policies)
    preprocessing.run(root)
    return read_records(root / preprocessing.CLEANED)


def test_preprocessing_removes_private_values_and_counts_every_row(tmp_path):
    secret = policy("A", local_file="C:\\Users\\someone\\project\\data\\raw\\x.html", review={"verified_by": "홍가상"},
                    note="홍가상님이 봄", signature={"original_human_verified_by": "홍가상"}, contact="010-1234-5678")
    save(tmp_path, [secret, secret, policy("B", region="인천광역시"), policy("C") | {"source_url": ""}])
    report = preprocessing.run(tmp_path)
    assert report["counts"] == {"ACCEPTED": 1, "DUPLICATE": 1, "OUT_OF_SCOPE": 1, "REJECTED": 1}
    text = (tmp_path / preprocessing.CLEANED).read_text(encoding="utf-8")
    assert not any(value in text for value in ("홍가상", "someone", "010-1234-5678", "original_human_verified_by"))
    assert "data/raw/x.html" in text


def test_preprocessing_stops_on_conflicting_duplicate(tmp_path):
    save(tmp_path, [policy("A"), policy("A", check=True)])
    with pytest.raises(ValueError, match="내용이 다릅니다"):
        preprocessing.run(tmp_path)


@pytest.mark.parametrize(("value", "expected"), [
    ("2026-05-06T10:00", ("2026-05-06", "10:00", "VALID")), ("2026-05-06", ("2026-05-06", None, "VALID")),
    ("2026-13-01", (None, None, "INVALID_VALUE")), ("2026-05-06T25:00", (None, None, "INVALID_VALUE")),
    (None, (None, None, "NOT_PROVIDED")),
])
def test_period_keeps_date_and_time(value, expected):
    assert preprocessing.split_datetime({"type": "fixed_window", "end": value}, "end") == expected


def test_recruitment_type_never_stores_open_or_closed(tmp_path):
    year = {"type": "rolling", "start": "2026-01-01", "end": "2026-12-31"}
    rows = cleaned(tmp_path, [policy("A"), policy("B", period=year),
                              policy("C", period={"type": "per_notice", "start": None, "end": None})])
    assert [youth.recruitment(row)["recruitment_type"] for row in rows] == ["ALWAYS_OPEN", "FIXED_PERIOD", "PER_NOTICE"]


def test_loan_columns_keep_conditions(tmp_path):
    rows = cleaned(tmp_path, [policy("A", benefit=LOAN), policy("B", benefit=BOTH), policy("C", benefit=SUBSIDY)])
    built = {row["product_id"]: row for row in loans.build(rows)[loans.LOANS]}
    assert set(built) == {"A", "B-DEPOSIT", "B-RENT", "C"}
    a, rent, c = built["A"], built["B-RENT"], built["C"]
    assert (a["rate_min"], a["rate_max"], a["rate_floor"]) == (Decimal("0.022"), Decimal("0.033"), Decimal("0.01"))
    assert (a["loan_limit_type"], a["base_term_months"], a["max_term_months"]) == ("CONDITIONAL", 24, 120)
    assert json.loads(a["benefit_conditions"])["max_krw_under25_single"] == 80
    assert (rent["rate_min"], rent["rate_type"], rent["monthly_limit_won"]) == (0, "CONDITIONAL", 5)
    assert {row["deposit_limit_won"] for row in built.values()} == {300}
    assert (c["rate_type"], c["rate_min"], c["rate_max"], c["rate_formula"]) == ("VARIABLE", None, None, "가상지수 + 1%p")
    assert all(row["effective_date"] is None for row in built.values())


def test_unconfirmed_and_dependent_policies_are_set_aside(root):
    report, counts = runner.execute("youth_policy", "tester", root=root, run="run1")
    assert report["status"] == "PENDING_APPROVAL"
    assert counts == {"input": 5, "INCLUDED": 2, "PENDING_REVIEW": 2, "OUT_OF_SCOPE": 1, "REJECTED": 0,
                      "output_rows": {youth.MASTER: 2, youth.REGION: 2}}
    folder = root / "storage/processed/.staging/youth_policy/runs/run1"
    regions = read_records(folder / youth.REGION)
    assert [(row["policy_id"], row["sido_code"], row["mapping_status"]) for row in regions] == [
        ("A", None, "NOT_APPLICABLE"), ("D", "11", "MATCHED")]
    assert read_records(folder / youth.MASTER)[0]["application_url"] == "https://example.com/b"
    pending = read_records(root / "storage/rejected/youth_policy/handling/run1" / f"pending_{youth.MASTER}")
    assert [row["policy_id"] for row in pending] == ["B", "C"]
    approval = read_json(root / "validation/youth_policy/handling/service_eligibility.json")["approvals"]
    assert [(row["eligibility_status"], row["service_eligible"]) for row in approval] == [("PENDING", False)]


def test_confirmation_releases_policy_and_its_dependents(root):
    preprocessing.run(root)
    version = read_records(root / preprocessing.CLEANED)[0]["source_version"]
    entry = {"policy_id": "B", "confirmed_by": "가상 확인자", "confirmed_at": "2026-12-20"}
    confirm(root, entry, version=version)
    _, counts = runner.execute("youth_policy", "tester", root=root, run="run1")
    assert (counts["INCLUDED"], counts.get("PENDING_REVIEW")) == (4, None)
    master = read_records(root / "storage/processed/.staging/youth_policy/runs/run1" / youth.MASTER)
    assert {row["policy_id"]: row["human_check_status"] for row in master}["B"] == "CONFIRMED"


@pytest.mark.parametrize(("entry", "version"), [
    ({"policy_id": "B", "confirmed_by": "가상", "confirmed_at": "2026-12-20"}, "다른 원본"),
    ({"policy_id": "B", "confirmed_by": "", "confirmed_at": "2026-12-20"}, None),
    ({"policy_id": "A", "confirmed_by": "가상", "confirmed_at": "2026-12-20"}, None),
])
def test_bad_confirmation_is_refused(root, entry, version):
    preprocessing.run(root)
    confirm(root, entry, version=version or read_records(root / preprocessing.CLEANED)[0]["source_version"])
    with pytest.raises(ValueError):
        runner.execute("youth_policy", "tester", root=root, run="run1")


def placed(key, placement, **extra):
    return {"policy_id": key, "placement": placement, "decided_by": "가상 결정자", "decided_at": "2026-12-20"} | extra


def test_placement_releases_policy_without_claiming_content_was_checked(tmp_path):
    rows = cleaned(tmp_path, [policy("A"), policy("B", check=True, benefit={"type": "guarantee"}, parent="A"),
                              policy("C", check=True, benefit={"type": "service"})])
    confirm(tmp_path, version=rows[0]["source_version"],
            placements=[placed("B", "UNDER_PARENT"), placed("C", "HELP_CARD")])
    _, counts = runner.execute("youth_policy", "tester", root=tmp_path, run="run1")
    assert (counts["INCLUDED"], counts.get("PENDING_REVIEW")) == (3, None)
    master = read_records(tmp_path / "storage/processed/.staging/youth_policy/runs/run1" / youth.MASTER)
    assert [(row["human_check_status"], row["display_placement"]) for row in master] == [
        ("NOT_FLAGGED", None), ("PLACEMENT_DECIDED", "UNDER_PARENT"), ("PLACEMENT_DECIDED", "HELP_CARD")]


@pytest.mark.parametrize("entry", [
    placed("B", "UNDER_PARENT"), placed("B", "모르는 위치"), placed("B", "HELP_CARD", decided_by=""),
    placed("A", "HELP_CARD"),
])
def test_bad_placement_is_refused(root, entry):
    preprocessing.run(root)
    confirm(root, version=read_records(root / preprocessing.CLEANED)[0]["source_version"], placements=[entry])
    with pytest.raises(ValueError):
        runner.execute("youth_policy", "tester", root=root, run="run1")


def test_rerun_is_identical_and_changed_input_is_refused(root):
    runner.execute("loan_products", "tester", root=root, run="run1")
    runner.execute("loan_products", "tester", root=root, run="run2", previous="run1")
    path = "validation/loan_products/handling/runs/run2/validation_report.json"
    assert read_json(root / path)["reproducibility"] == "PASS"
    save(root, [policy("D", region="서울특별시", benefit=SUBSIDY)])
    with pytest.raises(ValueError, match="입력이 다릅니다"):
        runner.execute("loan_products", "tester", root=root, run="run3", previous="run2")


def test_warning_names_why_each_policy_needs_attention():
    def rule(**changes):
        item = policy("X")
        item["policy_id"] = "X"
        item["rule_struct"] |= {"coverage": "partial", **changes}
        return item

    assert youth.attention_group(rule(inherits_from="P")) == ("INHERITS", "X(←P)")
    assert youth.attention_group(rule(unresolved=["한도 미정"])) == ("UNRESOLVED", "X(한도 미정)")
    assert youth.attention_group(rule(age={"min": None, "max": None}, tracks=[{"id": "a"}])) == ("NO_CONDITION", "X")
    assert youth.attention_group(rule()) == ("PER_NOTICE", "X")
