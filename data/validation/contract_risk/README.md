## 신규 법령 판본 기반 계약 위험 재연결 (Issue #110)

### 작업 목적

신규 법령 판본과 계약 위험 분석 데이터를 재연결하고,
공식 법령 상세 검증 결과를 근거 데이터에 연계한다.

### 실행 방법

    python -m data.handling.legal.run_contract_handling <legal_run_id>

    python -m data.handling.run_handling_pipeline contract_risk --previous <baseline_run_id> --legal <legal_run_id>

    python -m data.validation.contract_risk.verify_contract_relink <old_contract_run_id> <new_contract_run_id> <detail_verification_run_id>

### 검증 결과

- 계약 위험 레코드: 751건
- 위험 유형 및 규칙: 각각 16건
- 법령 연결 후보: 257건
- 법령 연결 상세 검증: 257/257 MATCH
- 위험 규칙 근거 검증: 16/16 MATCH
- 공식 조문 검증: 2428/2428 MATCH
- Lineage: 2374건
- JSONL 9종 재현성: PASS
- 신규 단위 테스트: 15 passed
- 전체 회귀 테스트: 451 passed
- 서브테스트: 4 passed
- 실패: 0건

### 실행 이력

- 법령: 20261221T114037_829c
- 법령 상세 검증: 20261221T115012_7988
- 재현성 비교 기준: 20261221T120412_b1c0
- 계약 위험: 20261221T120415_de53
- 재연결 검증: 20261221T120420_8a35

### 검증 산출물

    data/validation/contract_risk/relink_verification/runs/{run_id}/

- candidate_migration.jsonl
- contract_link_review.jsonl
- rule_evidence_review.jsonl
- relink_verification_report.json

### 남은 검토 사항

- 위험 규칙 16종의 법적 적용 적합성 검토
- 체크리스트 미연결 위험 규칙 7종 보완
- 계약 원문 근거 미확보 위험 규칙 1종 검토
- 피해예방 사례 및 판례의 신규 상류 실행 연결

판례 연계 상태는 UPSTREAM_RELINK_REQUIRED이며,
서비스 활용 승인 상태는 PENDING으로 유지한다.

기존 원천 및 승인 기록을 수정하지 않는다.