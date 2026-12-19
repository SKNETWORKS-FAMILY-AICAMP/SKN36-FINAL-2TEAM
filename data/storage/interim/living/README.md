# living

## 데이터 분야
생활비 및 소비지출

## 처리 단계
전처리 완료 데이터

실제 데이터 파일은 GitHub에 업로드하지 않습니다.

## 청년 삶 실태조사 2024 (WBS-047, Issue #80)

MDIS 원자료에서 만든 개인 단위 전처리 결과는 이 폴더에 저장하지 않습니다.
MDIS 이용조건 확인 전까지 레포 밖 제한 위치(`--output-dir`)에만 저장하며,
구조는 `{output-dir}/youth_life_survey_2024/runs/{run_id}/youth_life_survey_2024_cleaned.parquet`
+ `manifest.json`, `schema.json`, `validation_report.json`, 그리고 `latest_success.json`입니다.
원천 0행 또는 거부 행이 있으면 실패 처리하고 포인터를 바꾸지 않습니다.
Google Drive·S3·GitHub 등 일반 공유 경로에는 저장하지 않습니다.
자세한 규칙은 `data/preprocessing/README.md`를 참고합니다.
