"""생활비 기준값 계산 (Issue #89). 순수 함수만 둔다 (입출력·경로는 실행기 담당).

- 1인 가구(가구원수 1 + 가구주)만 사용한다. 1인이 아닌 가구는 제외한다.
- *_krw 컬럼만 사용한다. 다시 10000을 곱하지 않는다. 0과 결측을 구분한다.
  총생활비를 세부 항목 합으로 대체하지 않는다.
- 음수 파생값: 입력은 그대로 두고 해당 지표에서만 제외한다 (0으로 자르지 않음). 제외 사유와 유효 n을 기록한다.
- 세부 합 > 총생활비 행: 삭제하지 않고 경고 건수와 영향(제외 시 상대 변화)을 기록한다.
- 가구 가중치(기본 후보)와 개인 가중치(비교)를 같은 모집단·같은 유효 표본으로 계산한다.
- 가중평균·분위수는 정확 분수(Fraction)로 계산해 정렬·반올림 규칙을 결정적으로 만든다.
"""
import math
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

from data.common.promotion import digest

DATASET = "living_expenses"
UNIT = "KRW_PER_MONTH_HOUSEHOLD_CONSUMPTION"


def hid(*keys):
    return digest([DATASET, *keys])


def is_single(row, rule):
    return row["household_size"] == rule["household_size"] and row["household_head_code"] == rule["household_head_code"]


def round_half_up(value):
    """Fraction → 1원 단위 ROUND_HALF_UP 정수."""
    return int((Decimal(value.numerator) / Decimal(value.denominator)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def weighted_mean(pairs):
    total_w = sum(Fraction(w) for _, w, _ in pairs)
    return sum(Fraction(w) * y for y, w, _ in pairs) / total_w


def weighted_quantiles(pairs, ps):
    """역누적분포: (값, record_id) 오름차순, 누적가중치/총가중치 >= p 인 첫 값. ps 순서대로 반환."""
    fracs = [Fraction(p) for p in ps]
    if not pairs or any(not 0 < p <= 1 for p in fracs):
        raise ValueError("p must be in (0, 1] and pairs non-empty")
    ordered = sorted(pairs, key=lambda t: (t[0], t[2]))
    total = sum(Fraction(w) for _, w, _ in ordered)
    out = {}
    pending = sorted(set(fracs))
    cum, i = Fraction(0), 0
    for y, w, _ in ordered:
        cum += Fraction(w)
        while i < len(pending) and cum >= pending[i] * total:
            out[pending[i]] = y
            i += 1
        if i == len(pending):
            break
    for p in pending[i:]:
        out[p] = ordered[-1][0]
    return [out[p] for p in fracs]


def weighted_quantile(pairs, p):
    return weighted_quantiles(pairs, [p])[0]


def kish_n_eff(weights):
    s = sum(Fraction(w) for w in weights)
    s2 = sum(Fraction(w) ** 2 for w in weights)
    return float(s * s / s2)


def derived_value(row, total_field, subtract):
    """파생값. 결측이 있으면 None (0으로 대체하지 않음)."""
    values = [row.get(total_field), *(row.get(f) for f in subtract)]
    if any(v is None for v in values):
        return None
    return values[0] - sum(values[1:])


def valid_weight(w):
    """유한한 양수 가중치만 허용 (NaN·±무한대·0·음수·bool·비실수 제외)."""
    return isinstance(w, (int, float)) and not isinstance(w, bool) and math.isfinite(w) and w > 0


def population_rows(rows, pop, rule):
    region = set(pop["region_codes"]) if pop.get("region_codes") else None
    out = []
    for r in rows:
        if not is_single(r, rule):
            continue
        if region is not None and r["survey_region_code"] not in region:
            continue
        if pop["renter_only"] and not (r["monthly_rent_expense_krw"] or 0) > 0:
            continue
        out.append(r)
    return out


def measure_sample(pop_rows, measure, total_field, weight_fields):
    """같은 유효 표본: 파생값이 있고 음수가 아니며 모든 비교 가중치가 유효한 행."""
    valid, excluded = [], {"MISSING_VALUE": [], "NEGATIVE_DERIVED": [], "INVALID_WEIGHT": []}
    for r in pop_rows:
        y = derived_value(r, total_field, measure["subtract"])
        if y is None:
            excluded["MISSING_VALUE"].append(r["record_id"])
        elif y < 0:
            excluded["NEGATIVE_DERIVED"].append(r["record_id"])
        elif not all(valid_weight(r.get(f)) for f in weight_fields):
            excluded["INVALID_WEIGHT"].append(r["record_id"])
        else:
            valid.append((y, r))
    return valid, excluded


def impact_ratio(pairs, valid, mean, exceed, min_n):
    """세부합 > 총액 행을 뺐을 때 가중평균의 상대 변화. (ratio|None, status). 0원 값은 그대로 유효값으로 둔다."""
    if not exceed:
        return None, "NOT_APPLICABLE_NO_FLAGGED_ROWS"
    kept = [p for p, (_, r) in zip(pairs, valid) if not r.get("items_exceed_total")]
    if len(kept) < min_n:
        return None, "NOT_COMPUTED_REMAINING_N_BELOW_THRESHOLD"
    if mean == 0:
        return None, "NOT_COMPUTED_ZERO_BASE_MEAN"
    return round(float(weighted_mean(kept) / mean - 1), 6), "COMPUTED"


def disclosure_status(n_valid, n_eff, rule, internal):
    if n_valid < rule["suppress_below_n"]:
        return "SUPPRESSED_SMALL_N"
    if internal:
        return "INTERNAL_COMPARISON_ONLY"
    if n_valid >= rule["reference_min_n"] and n_eff >= rule["reference_min_n_eff"]:
        return "REFERENCE_CANDIDATE"
    return "INTERNAL_ONLY_BELOW_THRESHOLD"


def compute(rows, cfg, source):
    """rows: 전처리 레코드. source: {dataset_id, run_id, survey_year, reference_year, expense_period}.

    반환: benchmarks, distribution, lineage[(output, handled_id, input_record_id|output_id, kind)], summary
    """
    rule = cfg["single_household"]
    total_field = cfg["total_field"]
    weights = cfg["weights"]
    weight_fields = [w["field"] for w in weights]
    disc = cfg["disclosure"]
    step = cfg["distribution_percentiles"]

    non_single = sum(not is_single(r, rule) for r in rows)
    size_one_not_head = sum(r["household_size"] == rule["household_size"]
                            and r["household_head_code"] != rule["household_head_code"] for r in rows)

    benchmarks, distribution, lineage = [], [], []
    summary = {"input_rows": len(rows), "excluded_non_single_household": non_single,
               "size_one_but_not_head": size_one_not_head, "populations": {}}

    for pop in cfg["populations"]:
        pop_rows = population_rows(rows, pop, rule)
        internal_pop = pop["role"] == "INTERNAL_COMPARISON"
        summary["populations"][pop["id"]] = {"n_population": len(pop_rows), "measures": {}}
        for measure in cfg["measures"]:
            valid, excluded = measure_sample(pop_rows, measure, total_field, weight_fields)
            n_valid = len(valid)
            zero = sum(y == 0 for y, _ in valid)
            exceed = [r for _, r in valid if r.get("items_exceed_total")]
            dup = sum((r.get("duplicate_row_group_size") or 0) > 1 for _, r in valid)
            internal = internal_pop or measure["role"] != "PRIMARY_CANDIDATE"
            summary["populations"][pop["id"]]["measures"][measure["id"]] = {
                "n_valid": n_valid, "exclusions": {k: len(v) for k, v in excluded.items()},
            }
            for w in weights:
                field = w["field"]
                pairs = [(y, r[field], r["record_id"]) for y, r in valid]
                n_eff = kish_n_eff([p[1] for p in pairs]) if pairs else 0.0
                status = disclosure_status(n_valid, n_eff, disc, internal)
                stats = {"weighted_mean_krw": None, "p25_krw": None, "weighted_median_krw": None, "p75_krw": None,
                         "items_exceed_total_impact_ratio": None,
                         "items_exceed_total_impact_status": "NOT_COMPUTED_SUPPRESSED"}
                if status != "SUPPRESSED_SMALL_N":
                    mean = weighted_mean(pairs)
                    q = dict(zip(cfg["quantiles"], weighted_quantiles(pairs, cfg["quantiles"])))
                    stats = {"weighted_mean_krw": round_half_up(mean), "p25_krw": q["0.25"],
                             "weighted_median_krw": q["0.5"], "p75_krw": q["0.75"]}
                    stats.update(zip(("items_exceed_total_impact_ratio", "items_exceed_total_impact_status"),
                                     impact_ratio(pairs, valid, mean, exceed, disc["suppress_below_n"])))
                bid = hid("benchmark", pop["id"], measure["id"], field, cfg["calculation_version"])
                benchmarks.append({
                    "handled_record_id": bid,
                    "population_id": pop["id"],
                    "population_label": pop["label"],
                    "population_role": pop["role"],
                    "population_filter": _filter_text(pop, rule),
                    "measure_id": measure["id"],
                    "measure_label": measure["label"],
                    "measure_formula": measure["formula"],
                    "measure_role": measure["role"],
                    "weight_type": field,
                    "weight_role": w["role"],
                    "n_population": len(pop_rows),
                    "n_valid": n_valid,
                    "excluded_missing_value": len(excluded["MISSING_VALUE"]),
                    "excluded_negative_derived": len(excluded["NEGATIVE_DERIVED"]),
                    "excluded_invalid_weight": len(excluded["INVALID_WEIGHT"]),
                    "zero_value_count": zero,
                    "items_exceed_total_count": len(exceed),
                    "duplicate_group_row_count": dup,
                    "kish_n_eff": round(n_eff, 2),
                    **stats,
                    "unit": UNIT,
                    "quantile_method": cfg["quantile_method"],
                    "rounding_rule": cfg["rounding_rule"],
                    "source_dataset_id": source["dataset_id"],
                    "source_run_id": source["run_id"],
                    "survey_year": source["survey_year"],
                    "reference_year": source["reference_year"],
                    "expense_period": source["expense_period"],
                    "cpi_adjustment": "NONE",
                    "calculation_version": cfg["calculation_version"],
                    "disclosure_status": status,
                    "disclosure_rule_source": disc["rule_source"],
                    "rse_status": disc["rse_status"],
                    "official_basis_status": cfg["official_basis_status"],
                    "final_basis_status": "NOT_DECIDED",
                    "service_status": cfg["service_status"],
                    "service_eligible": False,
                })
                for y, r in valid:
                    lineage.append(("living_expense_benchmarks.parquet", bid, r["record_id"], "AGGREGATED_VALID_RECORD"))
                for reason, ids in excluded.items():
                    for rid in ids:
                        lineage.append(("living_expense_benchmarks.parquet", bid, rid, f"EXCLUDED_{reason}"))
                if status == "SUPPRESSED_SMALL_N":
                    continue
                ks = list(range(step, 100, step))
                values = weighted_quantiles(pairs, [Fraction(k, 100) for k in ks])
                for k, value in zip(ks, values):
                    did = hid("distribution", bid, k)
                    distribution.append({
                        "handled_record_id": did,
                        "benchmark_handled_record_id": bid,
                        "population_id": pop["id"],
                        "measure_id": measure["id"],
                        "weight_type": field,
                        "percentile": k,
                        "value_krw": value,
                        "n_valid": n_valid,
                        "unit": UNIT,
                        "quantile_method": cfg["quantile_method"],
                        "calculation_version": cfg["calculation_version"],
                        "disclosure_status": "INTERNAL_DISTRIBUTION_ONLY",
                        "service_status": cfg["service_status"],
                        "service_eligible": False,
                    })
                    lineage.append(("living_expense_distribution.parquet", did, bid, "USES_SAME_SAMPLE_AS"))
    return benchmarks, distribution, lineage, summary


def _filter_text(pop, rule):
    parts = [f"household_size == {rule['household_size']}", f"household_head_code == '{rule['household_head_code']}'"]
    if pop.get("region_codes"):
        parts.append(f"survey_region_code in {pop['region_codes']}")
    if pop["renter_only"]:
        parts.append("monthly_rent_expense_krw > 0")
    return " AND ".join(parts)


def official_reproduction(rows, survey_cfg, weight_fields):
    """결과보고서 표(전체/서울) 재현 여부. 통과 건수만 반환한다 (금액 미반환)."""
    tables = survey_cfg["official_reference_tables"]
    tol = Fraction(str(tables["tolerance_manwon"]))
    result = {}
    for field in weight_fields:
        passed = 0
        for t in tables["values"]:
            scope = rows if t["scope"] == "전체" else [r for r in rows if r["survey_region_code"] == "11"]
            pairs = [(r[f"{t['field']}_manwon"], r[field], r["record_id"]) for r in scope
                     if r[f"{t['field']}_manwon"] is not None and valid_weight(r[field])]
            if pairs and abs(weighted_mean(pairs) - t["value"]) <= tol:
                passed += 1
        result[field] = {"passed": passed, "total": len(tables["values"])}
    return result


def weight_comparison(benchmarks):
    """같은 모집단·지표에서 가구/개인 가중치 결과의 상대 차이 (비율만)."""
    by_key = {}
    for b in benchmarks:
        by_key.setdefault((b["population_id"], b["measure_id"]), {})[b["weight_type"]] = b
    out = {}
    for (pop, measure), pair in sorted(by_key.items()):
        hh, pw = pair.get("household_weight"), pair.get("person_weight")
        if not hh or not pw or hh["weighted_mean_krw"] in (None, 0):
            out[f"{pop}/{measure}"] = "SUPPRESSED_OR_MISSING"
            continue
        out[f"{pop}/{measure}"] = {
            "mean_relative_diff": round(pw["weighted_mean_krw"] / hh["weighted_mean_krw"] - 1, 4),
            "median_relative_diff": (round(pw["weighted_median_krw"] / hh["weighted_median_krw"] - 1, 4)
                                     if hh["weighted_median_krw"] else None),
            "kish_n_eff_household": hh["kish_n_eff"], "kish_n_eff_person": pw["kish_n_eff"],
        }
    return out
