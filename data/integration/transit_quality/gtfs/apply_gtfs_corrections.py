"""KTDB GTFS의 틀린 역 좌표와 빠진 환승을 고친 사본을 만든다.

원본은 고치지 않는다. 고친 stops.txt와 transfers.txt만 결과 폴더에 새로 쓴다.
나머지 파일(trips.txt, stop_times.txt 등)은 원본을 그대로 쓴다.

사용법: python apply_gtfs_corrections.py <GTFS 원본 폴더> <결과 폴더>
"""

import csv
import sys
from pathlib import Path

CORRECTION_DIR = Path(__file__).parent
STOP_CORRECTIONS = CORRECTION_DIR / "정류장_좌표_보정.csv"
TRANSFER_ADDITIONS = CORRECTION_DIR / "환승_추가.csv"

# GTFS 표준에서 2는 "최소 환승 시간이 필요한 환승"이다. 원본의 도시철도 환승도 모두 2다.
TRANSFER_TYPE_MIN_TIME = "2"


class CorrectionError(Exception):
    """보정표와 원본이 맞지 않아 고칠 수 없는 경우."""


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        return reader.fieldnames, list(reader)


def write_rows(path, columns, rows):
    # 원본과 같은 형식(BOM, CRLF)으로 써야 같은 코드로 읽을 수 있다.
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, columns, lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)


def correct_stops(stops, corrections):
    stop_by_id = {stop["stop_id"]: stop for stop in stops}
    for correction in corrections:
        stop_id = correction["stop_id"]
        stop = stop_by_id.get(stop_id)
        if stop is None:
            raise CorrectionError(f"원본에 없는 정류장입니다: {stop_id}")

        # KTDB가 새 판에서 직접 고쳤을 수 있으므로, 우리가 확인한 값일 때만 바꾼다.
        original = (float(stop["stop_lat"]), float(stop["stop_lon"]))
        expected = (float(correction["원본_위도"]), float(correction["원본_경도"]))
        if stop["stop_name"] != correction["stop_name"] or original != expected:
            raise CorrectionError(f"원본 값이 보정표와 다릅니다. 다시 확인하세요: {stop_id}")

        stop["stop_lat"] = correction["보정_위도"]
        stop["stop_lon"] = correction["보정_경도"]


def add_transfers(transfers, additions, stop_ids):
    known_pairs = {(row["from_stop_id"], row["to_stop_id"]) for row in transfers}
    for addition in additions:
        first, second = addition["stop_id_1"], addition["stop_id_2"]
        seconds = int(addition["환승_초"])
        if seconds <= 0:
            raise CorrectionError(f"환승 시간이 0초 이하입니다: {first}, {second}")

        for from_id, to_id in ((first, second), (second, first)):
            if from_id not in stop_ids:
                raise CorrectionError(f"원본에 없는 정류장입니다: {from_id}")
            if (from_id, to_id) in known_pairs:
                raise CorrectionError(f"이미 있는 환승입니다: {from_id} → {to_id}")
            known_pairs.add((from_id, to_id))
            transfers.append(
                {
                    "from_stop_id": from_id,
                    "to_stop_id": to_id,
                    "transfer_type": TRANSFER_TYPE_MIN_TIME,
                    "min_transfer_time": str(seconds),
                }
            )


def apply_corrections(source_dir, output_dir):
    if source_dir.resolve() == output_dir.resolve():
        raise CorrectionError("원본 폴더에는 결과를 쓸 수 없습니다.")

    stop_columns, stops = read_rows(source_dir / "stops.txt")
    transfer_columns, transfers = read_rows(source_dir / "transfers.txt")
    _, stop_corrections = read_rows(STOP_CORRECTIONS)
    _, transfer_additions = read_rows(TRANSFER_ADDITIONS)

    original_transfer_count = len(transfers)
    correct_stops(stops, stop_corrections)
    add_transfers(transfers, transfer_additions, {stop["stop_id"] for stop in stops})

    output_dir.mkdir(parents=True, exist_ok=True)
    write_rows(output_dir / "stops.txt", stop_columns, stops)
    write_rows(output_dir / "transfers.txt", transfer_columns, transfers)
    return len(stop_corrections), original_transfer_count, len(transfers)


def main():
    if len(sys.argv) != 3:
        sys.exit("사용법: python apply_gtfs_corrections.py <GTFS 원본 폴더> <결과 폴더>")

    try:
        corrected, before, after = apply_corrections(Path(sys.argv[1]), Path(sys.argv[2]))
    except (CorrectionError, FileNotFoundError) as error:
        sys.exit(f"보정하지 못했습니다. {error}")

    print(f"좌표 {corrected}곳을 고쳤고, 환승은 {before}줄에서 {after}줄이 되었습니다.")


if __name__ == "__main__":
    main()
