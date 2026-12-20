# 생활 인프라 핸들링 결과
- Run: amenity_handle_02
- 품질: WARNING
- Lineage: 639,778
- amenity_facility_master.parquet: 585,032
- amenity_duplicate_candidate.parquet: 27,373
## 미해결 사항
- Staging only; no service approval, no physical facility deduplication or administrative aggregation.
- Culture datasets are nationwide/unverified scope; do not count as Seoul until spatial join.
- Store medical/pharmacy rows retained as secondary source; unmatched secondary rows require review.
- Exact normalized-name/category candidates within 30m or exact address are review-only; renamed/alias/missing-coordinate duplicates may remain.
- Category mapping is a project proposal, not an authoritative taxonomy; store coverage is limited to observed leaf codes.
- Source rights, collection completeness and coordinate provenance review pending.