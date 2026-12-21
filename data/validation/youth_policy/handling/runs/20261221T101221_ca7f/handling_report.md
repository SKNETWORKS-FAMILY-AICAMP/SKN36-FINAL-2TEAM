# 데이터 핸들링 결과서
- 데이터셋: youth_policy
- 실행 ID: 20261221T101221_ca7f
- 품질 상태: WARNING
- Lineage: 52건
- 서비스 활용 승인: PENDING
- policy_master.jsonl: 26건
- policy_region_mapping.parquet: 26건

## 미해결 사항
- 제도 시행 기간이 원본에 없어 비워 둠(program_period_status=NOT_PROVIDED). 신청 기간은 따로 담음
- 다른 정책의 판정을 그대로 따르는 정책(원본 설계대로): FHI_NAT_004(←FHI_NAT_002), FHI_NAT_005(←FHI_NAT_001)
- 자격 조건이 없는 안내용 정책: FHI_NAT_018
- 원본에 풀지 못한 조건이 남은 정책: FHI_NAT_010(2027 공제 한도(공포 전))
- 공고·연도별 기준값이 필요해 '확인 필요'로 안내할 정책: FHI_NAT_009, FHI_NAT_012, FHI_NAT_017, FHI_SEO_005, FHI_SEO_006