from pydantic import ValidationError

from ...api.errors import ApiError
from .management_schemas import ClauseComparison, ContractFields, StandardCatalog, StandardComparison


def load_standard(raw: str) -> StandardCatalog | None:
    try:
        catalog = StandardCatalog.model_validate_json(raw)
    except ValidationError:
        return None
    names = {rule.field_name for rule in catalog.rules}
    if len(names) != len(catalog.rules) or any(
        rule.field_name not in rule.expected_fields.model_fields_set
        or getattr(rule.expected_fields, rule.field_name) is None
        for rule in catalog.rules
    ):
        return None
    sources = {}
    for rule in catalog.rules:
        evidence = rule.evidence
        if sources.setdefault(evidence.evidence_id, evidence) != evidence:
            return None
    return catalog


def compare_standard(fields: ContractFields, catalog: StandardCatalog | None) -> StandardComparison:
    if catalog is None:
        raise ApiError(503, "STANDARD_UNAVAILABLE", "검증된 표준 임대차계약서 기준을 사용할 수 없습니다.")
    fields = fields.for_review()
    items = []
    for rule in catalog.rules:
        value = getattr(fields, rule.field_name)
        if value is None or value == []:
            status, explanation = "MISSING", "확정된 계약 항목에서 확인할 수 없습니다."
        elif value == getattr(rule.expected_fields, rule.field_name):
            status, explanation = "MATCH", "표준 문서에 등록된 비교 기준과 같습니다."
        else:
            status, explanation = "DIFFERENT", "표준 문서에 등록된 비교 기준과 다릅니다."
        items.append(ClauseComparison(field_name=rule.field_name, status=status, explanation=explanation,
                                      citations=[rule.evidence]))
    return StandardComparison(items=items, standard_version=catalog.standard_version, warnings=[])
