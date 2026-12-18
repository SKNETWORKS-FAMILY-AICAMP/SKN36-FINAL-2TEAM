# data/handling

## 폴더 설명

전처리 완료 데이터의 계산, 집계, 파생변수 생성 및 규칙 구조화를 담당합니다.

- 입력: data/storage/interim/
- 출력: data/storage/processed/
- 통합: data/integration/
- 공통 모듈: data/common/
- 품질 검증: data/validation/

공통 데이터 핸들링 지침 V1.4를 적용합니다.

## 통합 핸들링 파이프라인

공통 pipeline.py를 기반으로 금융, 법령, 계약 데이터를 처리한다.

### 실행 방법

금융:

```bash
python -m data.handling.run_handling_pipeline finance_legal --previous PREVIOUS_RUN_ID
```

법령:

```bash
python -m data.handling.run_handling_pipeline legal_rag --previous PREVIOUS_RUN_ID --date YYYY-MM-DD
```

계약:

```bash
python -m data.handling.run_handling_pipeline contract_risk --previous PREVIOUS_RUN_ID --legal LEGAL_RUN_ID
```

### 공통 처리 사항

- 실행 ID 자동 생성
- 기존 핸들링 로직 재사용
- 데이터 재현성 및 무결성 검증
- 관리 산출물 생성
- 활용 승인 대기 기록 생성
- 단계별 실행 상태 및 소요 시간 기록
- 실패 시 후속 단계 실행 차단

### 실행 결과 저장 경로

validation/{dataset}/pipeline/runs/{run_id}/pipeline_report.json

### 검증 결과

- 금융 데이터: PASS
- 법령 데이터: PASS
- 계약 데이터: PASS
- 전체 테스트: 180 passed
- 서브테스트: 4 passed

### 제한 사항

- 피해예방 사례 연동 미완료
- 실제 데이터 활용 승인 대기
- 수집 및 전처리 자동 실행 미포함
- 금융 핸들링 동시 실행 금지
- 운영 DB 적재 및 스케줄러 미포함

관련 이슈: #73