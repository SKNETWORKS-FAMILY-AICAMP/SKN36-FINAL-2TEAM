# #124 — 임대차 법령 S3 원천 결합 및 로컬 재처리

기존 `finance_legal_local_adapters`의 로컬 검토용 재실행을 S3 원천 수집 매니페스트와 결합하는 독립 진입점이다. 기존 Glue 월간 Worker, 체크포인트, 수집 스케줄은 변경하지 않는다.

- `--baseline`, `--current`는 동일한 `update_dependencies.json`으로 생성한 실제 원천 관측 파일이다.
- 변경 없음: AWS 연결, 원본 다운로드, 핸들러 호출 없이 종료한다.
- 변경 있음: 최신 원천 manifest의 바이트 지문과 전체 관측 이력의 일관성을 확인한다. `--verify-source`에 한해서 S3를 읽고, 실제 최신 관측을 재확인한다.
- `--execute-local`: 기존 수집 정책상 허용된 `collect` 판본과 `source_manifest.json`을 검증한다. 원본 JSON과 네이티브 manifest를 격리된 임시 디렉터리에 다운로드하고 해시·크기·16개 법령 수집 계약을 검사한다. 기존 전처리와 `handle_laws`를 호출하고 출력·계보·원천·코드 해시를 검증한 뒤 `data/storage/.runs/law_source_replay/<run>/`에 후보 JSONL 2개와 보고서를 저장한다. 동일 출력 경로를 덮어쓰지 않는다.
- 과거 `local_backfill`의 generic `source_evidence.json`은 실제 수집 manifest가 아니다. 이를 네이티브 manifest로 변환하거나 생성하지 않는다. 수집 건수/판본이 변경되면 별도 정책 검토가 필요하다.
- 이 모듈은 전체 RAG corpus 재생성, 재현성 검증, 서비스 승인, S3 후보 발행, 월간 상태 관리 및 체크포인트 갱신을 하지 않는다. 따라서 임대차 법령 노드는 여전히 기존 `NATIVE_LOCAL` 분류를 유지한다.
- 기존 격리 재생 코드에 `common/redaction.py`를 추가했다. 실제 `common/manifest.py`의 필수 의존성이다.
- 변경 판정은 기존의 바이트 SHA256 지문 정책이다. 수집 시각만 변경되는 경우에도 차이가 발생할 수 있으며, 의미 기반 동일성 판정은 별도 검토해야 한다.

```powershell
python -m pytest data/tests/test_law_source_replay.py -q
python -m data.pipelines.run_law_source_replay --baseline $obs --current $obs
```

실제 다음 갱신에서 새로운 관측 파일을 확보한 뒤 명시적으로 검토/실행한다. `$newObs`는 새 실제 관측 경로이며 임의 변경한 테스트 문서가 아니다.

```powershell
python -m data.pipelines.run_law_source_replay --baseline $obs --current $newObs --verify-source
python -m data.pipelines.run_law_source_replay --baseline $obs --current $newObs --execute-local
```

검증은 현재 모의 S3/핸들러 단위 테스트까지만 완료되었다. 실제 수집 판본을 이용한 전체 재처리는 미검증이다. AWS Glue/RDS/S3 쓰기 없음.
