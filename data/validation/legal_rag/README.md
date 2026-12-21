# 법령 데이터 검증

## 1. 목적

국가법령정보센터 공식 API와 기존 법령 핸들링 데이터를
비교하여 현행 판본, 시행일 및 조문 내용의 정합성을 검증한다.

미검증 법령이 PostgreSQL 및 pgvector 기반 RAG 서비스에
사용되는 것을 방지한다.

## 2. 실행 방법

프로젝트 루트의 .env에 LAW_API_OC를 설정한다.

국가법령정보 공동활용 API의 시행일 기준 목록 JSON 및
본문 XML 조회 권한이 필요하다.

실행 명령:

    python -m data.validation.legal_rag.verify_law_editions <source_run_id>

## 3. 검증 항목

- 원천 핸들링 데이터 SHA-256 무결성
- 법령 ID 및 MST
- 공포일 및 공포번호
- 현행 법령 시행일
- 공식 목록과 본문 메타데이터 일치 여부
- 최상위 조문 원문 일치 여부
- 조문 추가, 변경 및 제외 여부
- API 응답 오류 및 인증정보 노출 방지
- 후속 처리 대상 자동 분류

## 4. 후속 처리 상태

| 상태 | 설명 |
|---|---|
| RECOLLECT_REQUIRED | 법령 재수집 필요 |
| DETAILED_REVIEW_REQUIRED | 하위 조문 및 적용 조건 검토 필요 |
| VERIFICATION_REQUIRED | API 오류 또는 검증 불가 |

## 5. 결과 저장 경로

    data/validation/legal_rag/edition_verification/runs/
        {run_id}/edition_verification_report.json

기존 핸들링 데이터와 검증 결과는 덮어쓰지 않는다.

## 6. 실제 검증 결과

- 검증일: 2026-12-21
- 원천 실행 ID: 20261218T225402_7631
- 검증 실행 ID: 20261221T111206_aad8
- 전체 법령: 16개
- 판본 메타데이터 일치: 12개
- 공식 본문 메타데이터 일치: 16개
- 최상위 조문 일치: 12개
- 재수집 필요: 6개
- 세부 검토 필요: 10개
- API 오류: 0건

## 7. 테스트

    python -m pytest data/tests/test_law_editions.py -v

    python -m pytest data/tests -q

전체 회귀 테스트: 374 passed, 4 subtests passed

## 8. 활용 제한

판본 및 조문 검증 결과는 기술적 정합성 검증 결과이며
법적 적용 적합성이나 서비스 활용 승인을 의미하지 않는다.

하위 항·호·목, 부칙, 경과조치 및 법령 참조 관계는
후속 검증 대상으로 관리한다.

검증 결과에 따른 자동 승인 및 pgvector 적재는 수행하지 않는다.