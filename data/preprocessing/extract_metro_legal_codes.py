"""국토교통부 전국 법정동코드 CSV에서 서울·인천·경기 행을 추출한다."""

import argparse
import csv
import re
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory


STORAGE = Path(__file__).resolve().parents[1] / "storage"
DEFAULT_INPUT = STORAGE / "raw" / "국토교통부_전국 법정동_20260630.csv"
DEFAULT_OUTPUT = STORAGE / "interim" / "국토교통부_수도권_법정동_20260630.csv"
CODE_COLUMN = "법정동코드"
REGIONS = {"11": "서울특별시", "28": "인천광역시", "41": "경기도"}
LEGAL_CODE = re.compile(r"[0-9]{10}")


def extract(source, output):
    if source.resolve() == output.resolve() or (output.exists() and source.samefile(output)):
        raise ValueError("입력 파일과 출력 파일이 같습니다.")

    counts = Counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".metro-legal-", dir=output.parent) as work:
        pending = Path(work) / output.name
        with (
            source.open(encoding="utf-8-sig", newline="") as infile,
            pending.open("w", encoding="utf-8-sig", newline="") as outfile,
        ):
            reader = csv.reader(infile, strict=True)
            header = next(reader, [])
            if CODE_COLUMN not in header or len(header) != len(set(header)):
                raise ValueError(f"{source.name} 헤더에서 유일한 {CODE_COLUMN} 열을 찾을 수 없습니다.")
            code_index = header.index(CODE_COLUMN)
            writer = csv.writer(outfile)
            writer.writerow(header)
            for row in reader:
                if len(row) != len(header) or not LEGAL_CODE.fullmatch(row[code_index].strip()):
                    raise ValueError(f"{source.name} {reader.line_num:,}행의 열 수 또는 법정동코드 형식 오류")
                prefix = row[code_index].strip()[:2]
                if prefix in REGIONS:
                    writer.writerow(row)
                    counts[prefix] += 1
        missing = [name for prefix, name in REGIONS.items() if not counts[prefix]]
        if missing:
            raise ValueError(f"수도권 지역 행을 찾을 수 없습니다: {', '.join(missing)}")
        pending.replace(output)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="국토교통부 전국 법정동코드 CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="수도권 법정동코드 CSV 저장 경로")
    args = parser.parse_args()
    try:
        counts = extract(args.input, args.output)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"수도권 법정동코드 추출 실패: {error}\n")

    summary = ", ".join(f"{name} {counts[prefix]:,}행" for prefix, name in REGIONS.items())
    print(f"수도권 법정동코드 {sum(counts.values()):,}행 저장 ({summary}): {args.output}")


if __name__ == "__main__":
    main()
