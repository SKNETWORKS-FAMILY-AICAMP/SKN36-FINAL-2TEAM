# DH-043 정책·대출·공공임대 자격조건 핸들링 (#56)

## 범위

- 정책 26종, 대출 상품 5종, 공공임대 공고 6종을 대상으로 검증된 상류 실행의 구조화된 조건을 보존한다.
- 정책 및 대출의 중첩 AND/OR, 신청자 제외 NOT, 포함·제외 경계값, 자격 상속 및 지역 참조를 구조화한다. 유형별 조건과 정책 전체 연령 조건의 적용 범위가 모호하면 별도로 검토한다.
- 조건의 원문, 예외 메모, 공식 출처 URL, 외부 기준값 참조 및 출처 버전을 보존한다. 조건을 임의로 실행 가능한 규칙으로 확정하지 않는다.
- 공공임대 공고의 상세 자격조건이 미제공이면 UNKNOWN으로 유지하고, 일반 제도 조건을 공고에 자동 적용하지 않는다.
- 공식 원문 대조, 연도별 기준값 및 예외 조건 확정 전에는 `decision_enabled=false`, `service_eligible=false`, `official_basis_verified=false`를 유지한다. 공통 품질 게이트에 `official_condition_review=BLOCKED`를 기록하여 승격을 차단한다.
- 정책 추천 API, 실제 사용자 판정, DB 적재, RAG 청킹 및 임베딩은 범위 밖이다.

## 실행

상류 파일 및 Git의 관리 산출물을 `data/configs/policy_eligibility.yaml`에 지정한 실행 ID에 맞춰 배치한다.

```powershell
$baseline = python -c "from data.common.manifest import new_run_id; print(new_run_id())"
python -m data.handling.policy.run_policy_eligibility_handling --actor "안효원" --run-id $baseline --run-tests
if ($LASTEXITCODE -ne 0) { throw "Baseline failed" }
$final = python -c "from data.common.manifest import new_run_id; print(new_run_id())"
python -m data.handling.policy.run_policy_eligibility_handling --actor "안효원" --run-id $final --previous-run $baseline --run-tests
if ($LASTEXITCODE -ne 0) { throw "Reproducibility failed" }
```

출력은 `.staging/policy_eligibility/runs/{run_id}/`, 관리 산출물은 `data/validation/policy_eligibility/handling/runs/{run_id}/`에 저장한다. 공식 원문 검토가 완료되기 전에는 운영으로 승격하지 않는다. 상류 데이터와 실제 생성 산출물은 커밋하지 않는다.
