# 데이터 핸들링 결과서
- 데이터셋: public_rental_notices
- 실행 ID: 20261221T111233_ddcb
- 품질 상태: WARNING
- Lineage: 32건
- 서비스 활용 승인: PENDING
- public_rental_notices.parquet: 6건
- public_rental_supplies.parquet: 16건

## 미해결 사항
- 신청 자격(eligibility_text): API가 주지 않아 비워 둠. 공고문 링크로 안내
- 모집 상태: 저장하지 않음. 조회할 때 신청 기간(start_date·end_date)으로 계산
- 단지 없이 시군구별로 묶인 공급 16건: 보증금·월세는 원천이 주지 않아 비움(amount_basis=NOT_PROVIDED)