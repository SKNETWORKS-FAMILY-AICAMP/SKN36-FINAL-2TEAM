"""기존 기본개요 정제본에서 서울 행을 골라 원본 열을 복원하고 주소 키를 검증한다."""

import argparse
import csv
import re
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile

from data.integration.enrich_rent import csv_rows
from data.preprocessing.subset_building_data import DATASETS, KIND, LOT, PK, PROGRESS_INTERVAL, Geography, parse_row, zip_rows


STORAGE = Path(__file__).resolve().parents[1] / "storage"
BUILDING_INTERIM = STORAGE / "interim"
RAW_DIR = STORAGE / "raw"
SNAPSHOT = "202610"
DEFAULT_INPUT = BUILDING_INTERIM / f"수도권_건축물대장_기본개요_{SNAPSHOT}_정제.csv"
DEFAULT_RAW = RAW_DIR / "국토교통부_건축물대장_기본개요+(2026년+10월).zip"
DEFAULT_LEGAL = RAW_DIR / "국토교통부_전국 법정동_20260630.csv"
DEFAULT_OUTPUT = BUILDING_INTERIM / f"서울특별시_건축물대장_기본개요_{SNAPSHOT}_정제.csv"
BASIC = DATASETS["basic"]
LEGAL_KEY, PARCEL_KEY, ORIGINAL_ROW = "결합_법정동코드", "결합_지번키", "원본_행"
INPUT_COLUMNS = (*BASIC.kept, LEGAL_KEY, PARCEL_KEY, ORIGINAL_ROW)
SPECIAL_ADDRESS = ("특수지_명", "블록", "로트")
ROAD_FIELDS = ("새주소_도로_코드", "새주소_지상지하_코드", "새주소_본_번", "새주소_부_번")
RAW_COLUMNS = ("대장_구분_코드", "외필지_수", *ROAD_FIELDS, "생성_일자")
OUTPUT_COLUMNS = (
    *BASIC.kept, *RAW_COLUMNS, LEGAL_KEY, PARCEL_KEY, "도로명주소_키",
    "법정동키_상태", "지번키_상태", "도로명주소키_상태",
    "건물관리번호", "행정동코드", "건물_행정동_연결_상태",
    "기준월", "원본_파일", ORIGINAL_ROW,
)


def seoul_rows(source, counts):
    previous = 0
    seen = set()
    for _, row in csv_rows(source, INPUT_COLUMNS, exact=True):
        counts["수도권 입력"] += 1
        district = row[LOT[0]].strip()
        if not re.fullmatch(r"11[0-9]{3}", district):
            continue
        pk = row[PK]
        line = row[ORIGINAL_ROW].strip()
        if not pk.strip() or row[KIND].strip() not in {"1", "2", "3"}:
            raise ValueError(f"{source.name}의 서울 행에 대장 PK 또는 대장 종류 오류가 있습니다.")
        if not re.fullmatch(r"[1-9][0-9]*", line):
            raise ValueError(f"{source.name}의 서울 행에 유효한 원본_행이 없습니다.")
        number = int(line)
        if number <= previous or pk.strip() in seen:
            raise ValueError(f"{source.name}의 서울 원본 {number:,}행이 중복되었거나 순서가 바뀌었습니다.")
        previous = number
        seen.add(pk.strip())
        counts["서울 대상"] += 1
        yield number, row


def road_key(source_row):
    code, level, main, sub = (source_row[field].strip() for field in ROAD_FIELDS)
    if not all((code, level, main, sub)):
        return "", "도로명주소 구성값 누락"
    if (
        not re.fullmatch(r"[0-9]{12}", code) or not int(code)
        or level not in {"0", "1"}
        or not re.fullmatch(r"[0-9]{1,5}", main) or not int(main)
        or not re.fullmatch(r"[0-9]{1,5}", sub)
    ):
        return "", "도로명주소 구성값 형식 오류"
    return f"{code}:{level}:{int(main)}:{int(sub)}", "확정"


def checked_key(original, calculated, missing_reason):
    original = original.strip()
    if original and original != calculated:
        return "", "기존 키와 재계산 결과 불일치"
    if not original:
        return "", "기존 키 미제공" if calculated else missing_reason
    return calculated, "확정"


def prepare_row(row, raw, geography, source_name):
    legal, legal_status = checked_key(row[LEGAL_KEY], geography.legal_dong(row), "법정동코드 미확인")
    if not legal:
        parcel, parcel_status = "", "법정동 키 미확정"
    else:
        reason = "특수지 주소의 일반 지번 미확인" if any(row[c].strip() for c in SPECIAL_ADDRESS) else "일반 지번 미확인"
        parcel, parcel_status = checked_key(row[PARCEL_KEY], geography.parcel(row), reason)
    road, road_status = road_key(raw)
    return {
        **{column: row[column] for column in BASIC.kept},
        **{column: raw[column] for column in RAW_COLUMNS},
        LEGAL_KEY: legal, PARCEL_KEY: parcel, "도로명주소_키": road,
        "법정동키_상태": legal_status, "지번키_상태": parcel_status, "도로명주소키_상태": road_status,
        "건물관리번호": "", "행정동코드": "", "건물_행정동_연결_상태": "외부 자료 미연결",
        "기준월": SNAPSHOT, "원본_파일": source_name, ORIGINAL_ROW: row[ORIGINAL_ROW],
    }


def write_seoul(writer, source, archive, geography, counts):
    with closing(seoul_rows(source, counts)) as selected, closing(zip_rows(archive, BASIC)) as original:
        target = next(selected, None)
        if target is None:
            raise ValueError("기존 정제본에 서울 대상 행이 없습니다.")
        for number, raw in original:
            if number % PROGRESS_INTERVAL == 0:
                print(f"전국 원본 {number:,}행 확인 / 서울 {counts['서울 저장']:,}행 준비", flush=True)
            expected_number, row = target
            if number != expected_number:
                continue
            source_row, reason = parse_row(raw, BASIC)
            if source_row is None:
                raise ValueError(f"전국 원본 {number:,}행 읽기 실패 ({reason})")
            if any(row[column] != source_row[column] for column in BASIC.kept):
                raise ValueError(f"전국 원본 {number:,}행의 대장 PK 또는 기존 정제 열 불일치")
            result = prepare_row(row, source_row, geography, archive.name)
            writer.writerow(result)
            counts["서울 저장"] += 1
            for column in ("법정동키_상태", "지번키_상태", "도로명주소키_상태"):
                counts[(column, result[column])] += 1
            target = next(selected, None)
            if target is None:
                break
        if target is not None:
            raise ValueError(f"전국 원본에서 {target[0]:,}행을 찾지 못했습니다.")


def export(source, archive, legal, output):
    for path in (source, archive, legal):
        if not path.is_file():
            raise FileNotFoundError(path)
        if output.resolve() == path.resolve() or (output.exists() and output.samefile(path)):
            raise ValueError("출력은 기존 정제본, 원본 ZIP, 법정동 기준표와 별도 파일이어야 합니다.")
    geography = Geography(legal)
    counts = Counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8-sig", newline="", dir=output.parent,
            prefix=".서울_기본개요_", suffix=".tmp", delete=False, buffering=1024 * 1024,
        ) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            write_seoul(writer, source, archive, geography, counts)
        if counts["서울 대상"] != counts["서울 저장"]:
            raise ValueError("서울 대상과 저장 행 수가 일치하지 않습니다.")
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"수도권 {counts['수도권 입력']:,}행 중 서울 {counts['서울 저장']:,}행 저장")
    for label, count in counts.items():
        if isinstance(label, tuple):
            print(f"{label[0]} / {label[1]} {count:,}행")
    print(output.resolve())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="202610 수도권 기본개요 정제 CSV")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="같은 202610 건축HUB 기본개요 원본 ZIP")
    parser.add_argument("--legal", type=Path, default=DEFAULT_LEGAL, help="전국 법정동 코드 CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="서울 기본개요 정제 CSV 별도 출력 경로")
    args = parser.parse_args()
    try:
        export(args.input, args.raw, args.legal, args.output)
    except (OSError, BadZipFile, KeyError, ValueError, csv.Error) as error:
        parser.exit(1, f"서울 기본개요 정제 실패 ({error})\n")
    except KeyboardInterrupt:
        parser.exit(130, "서울 기본개요 정제를 중단했습니다.\n")


if __name__ == "__main__":
    main()
