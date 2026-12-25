# 월간 법령 RAG 검토 코퍼스 증분 처리 (#124)

`run_law_corpus_update.py`는 기존 `run_law_source_replay`와 네이티브 법령/RAG 핸들러를 재사용한다. 새 임대차 법령 원천을 S3에서 검증한 뒤 로컬 검토 후보를 생성한다. 기존 검토 완료 문서 마스터 및 보충 법령 전처리본은 명시적으로 지정한 과거 실행의 manifest와 report 해시로 고정한다. 원본 문서 다운로드나 OCR 재실행은 하지 않는다.

## 변경 감지 (오프라인)

```powershell
python -m data.pipelines.run_law_corpus_update --baseline $obs --current $current
```

- `UNCHANGED_IN_OBSERVED_SCOPE`: 변경이 관측되지 않아 처리 생략. 미관측 자료가 최신임을 의미하지 않는다.
- `REVIEWED_REFERENCE_REQUIRED`: 신규 법령 원천 검증과 기존 문서/보충 법령 참조 검토가 필요하다.
- `REFERENCE_REBUILD_REQUIRED`: 문서 또는 보충 법령 변경. 이전 판본을 조용히 재사용하지 않는다. 해당 참조 갱신이 별도로 필요하다.
- `LAW_SOURCE_BLOCKED`: 원천 변경 이력 또는 저장 권한 문제.

## 신규 법령 처리 (검토된 참조가 있을 때만)

```powershell
$prior = '20261221T114037_829c'
$folder = "data/validation/legal_rag/handling/runs/$prior"
$mp = (Get-FileHash "$folder/manifest.json" -Algorithm SHA256).Hash.ToLowerInvariant()
$rp = (Get-FileHash "$folder/validation_report.json" -Algorithm SHA256).Hash.ToLowerInvariant()
python -m data.pipelines.run_law_corpus_update --baseline $obs --current $current `
    --execute-local --prior-run $prior --manifest-sha256 $mp --report-sha256 $rp `
    --reviewed-by '<검토자>' --review-ref '<실제 문서와 보충 법령 판본 검토 근거>'
```

해시 계산 자체가 판본 승인이나 권리 검토를 의미하지 않는다. 위 명령은 실제 자료 검토 후 실행한다. 미관측 참조의 최신성은 확인되지 않으며 명시적 검토 근거가 필요하다. `run_id`별 독립 작업공간에서 기존 법령 중복/계층/참조/문서 품질/코퍼스 생성 모듈을 실행한다. 입력 파일 및 생성 결과의 해시, 레코드 ID, 참조 FK, 부모 순환, 후보 수를 검증한다. `candidate_lineage.jsonl`은 신규 법령 replay 결과 및 기존 문서 마스터/보충 법령 입력의 직접 참조이며 기존 정식 `lineage.parquet`을 대체하지 않는다.

출력: `data/storage/.runs/law_corpus_update/<run_id>/`. 기존 서비스 스키마나 승인 파일을 수정하지 않는다. 신규 법령 replay의 별도 로컬 산출물은 보존된다. 문서 및 보충 법령이 실제 최신인지, 재현성, 공식 법령 판본 대조, 계약 위험 규칙 재연결, 벡터 임베딩, S3 후보 저장, Glue worker 통합은 아직 검증 또는 구현되지 않았다. 자동 서비스 승격 및 RDS 쓰기 없음.
