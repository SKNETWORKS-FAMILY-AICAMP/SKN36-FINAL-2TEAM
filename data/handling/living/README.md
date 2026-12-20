# living

## 폴더 설명

생활비 및 지출 기준

## living_expenses (Issue #89)

2024 청년 삶 실태조사 1인 가구의 월평균 소비지출 기준값 후보를 계산한다. 상태: `BLOCKED_PENDING_MDIS_TERMS`.

- 실행: `python -m data.handling.living.run_living_expenses_handling --root C:/FHI_restricted/mdis --actor <실행자> [--previous-run <run>] [--run-tests]`
- 설정: `data/configs/living_expenses.yaml`
- 원자료·개인 단위 자료·집계 금액·lineage·관리 산출물은 모두 제한 root에만 둔다. 레포에는 코드·설정·합성 테스트만 둔다. 콘솔에는 금액을 출력하지 않는다.
- 모집단: S1 전국 청년 1인 가구, S2 서울 청년 1인 가구 (MVP 후보, 최종 기준 미정). 월세 > 0 모집단은 내부 비교용.
- 지표: B = 총생활비 − 월세 (기본 후보), A = 총생활비, C = 총생활비 − 월세 − 교통비 (내부). 교통비에 차량 유지비가 포함되어 대중교통비만 분리할 수 없고, 교통비를 따로 빼면 이중 차감될 수 있다.
- 가중치: 가구 가중치(기본 후보)와 개인 가중치(비교)를 같은 유효 표본으로 계산. 공식 기준 미확정. 가중치 합을 모집단 수로 쓰지 않는다.
- 통계: 가중평균, 가중 P25·중앙값·P75 (역누적분포, 정확 분수), Kish n_eff. n < 10 미제공, n·n_eff ≥ 30 참고 후보 (프로젝트 내부 잠정 규칙, 통계청 공식 기준 아님). 설계 기반 RSE는 계산하지 않는다.
- 0과 결측을 구분하고, 음수 파생값은 해당 지표에서만 제외한다 (입력 보존, 0으로 자르지 않음). 사용자 본인 입력이 우선이며 통계로 사용자 특성을 추론하지 않는다.
- 1.1.0: 유한한 양수 가중치만 사용한다 (NaN·±무한대·0·음수 제외). 세부합 초과 영향률은 분모(평균)가 0이면 NULL과 `NOT_COMPUTED_ZERO_BASE_MEAN`으로 남긴다. 입력 manifest가 2024 청년 삶 실태조사(지출 기준 2023년)인지와 연령 코드(19~34세 3구간)를 검증한다.
- 분포표(`living_expense_distribution`)는 기준값 표의 산출값에서 계산한 것이 아니라 같은 유효 표본으로 계산한 것이다. lineage 관계는 `USES_SAME_SAMPLE_AS`이고, 원천 레코드 추적은 기준값 행의 lineage로 한다.
- 운영 실행은 설정의 `approved_restricted_roots`(C:/FHI_restricted/mdis)만 허용한다. `--previous-run`을 주면 데이터 파일과 lineage 재현성을 따로 판정한다.
