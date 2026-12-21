"""Prepare the DH-064 CSV from the 2026-10-01 Korean administrative classification workbook."""

import argparse
import csv
import re
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from data.common.promotion import DATA, require, safe
from data.handling.region.run_sgis_admin_mapping import admin_input, relative, sgis_input
from data.integration.map_sgis_admin_dongs import (
    YONGSIN,
    YONGSIN_SPLIT_DATE,
    YONGSIN_SUCCESSORS,
    official_pairs,
)


CROSSWALK = "2-2. 연계표_행정동 및 법정동(기준시점)"
CHANGES = "1. 행정구역 변경내역"
WORKBOOK_DATE = "2026-10-01"
SGIS_DATE = date(2025, 6, 30)
ADMIN_DATE = date(2026, 10, 30)
FIELDS = (
    "sgis_code", "admin_dong_id", "sgis_reference_date", "admin_reference_date",
    "source_locator", "effective_from", "effective_to",
)


def workbook_relations(workbook, sgis, admin):
    sheet = workbook[CROSSWALK]
    require("2026.10.1.기준" in str(sheet["A1"].value), "Expected the 2026-10-01 workbook")
    require((sheet["F2"].value, sheet["G2"].value) == ("행정구역분류", "행정기관코드"),
            "Unexpected F/G column headings")
    pairs = {}
    for row_no, row in enumerate(sheet.iter_rows(min_row=3, max_col=7, values_only=True), start=3):
        city, district, sgis_name, admin_name, _, sgis_value, admin_value = row
        if city != "서울특별시":
            continue
        s, a = str(sgis_value), str(admin_value)
        if re.fullmatch(r"11(?:[0-9]{3})?", s):
            continue  # City and district totals.
        require(re.fullmatch(r"11[0-9]{6}", s) and re.fullmatch(r"11[0-9]{8}", a),
                f"Invalid Seoul dong codes at {CROSSWALK} row {row_no}: {s}/{a}")
        require(a in admin and (district, admin_name) ==
                (admin[a]["sigungu_name"], admin[a]["eup_myeon_dong_name"]),
                f"Administrative code or name differs from #79 at row {row_no}: {a}")
        if s in sgis:
            require(str(sgis_name).replace(".", "·") == sgis[s]["admin_dong_name"].replace(".", "·"),
                    f"SGIS dong name differs at row {row_no}: {s}")
        # Several legal dongs can repeat the same F/G pair. Keep the first source location.
        pairs.setdefault((s, a), f"{CROSSWALK}!F{row_no}:G{row_no}")

    require(len(pairs) == len({s for s, _ in pairs}) == len({a for _, a in pairs}) == 427,
            "Expected 427 distinct one-to-one Seoul pairs in the October 1 workbook")
    return pairs


def historical_relations(workbook, pairs):
    sheet = workbook[CHANGES]
    require(sheet["B497"].value == "2025.7.1. 행정구역 변경현황" and
            tuple(str(sheet[cell].value) for cell in ("D500", "E500")) == (YONGSIN, "1123053600"),
            "Missing the official Yongsin-dong split date or predecessor codes")
    successors = {}
    for row_no in (500, 502):
        s, a = (str(sheet[f"{column}{row_no}"].value) for column in ("I", "J"))
        require((s, a) in pairs, f"Split successor is absent from the current crosswalk: {s}/{a}")
        successors[a] = (s, f"{CHANGES}!B497,D500:E500,I{row_no}:J{row_no}; {pairs[s, a]}")
    require(successors.keys() == YONGSIN_SUCCESSORS, "Unexpected Yongsin-dong successor codes")
    return successors


def mapping_rows(workbook, sgis, admin):
    pairs = workbook_relations(workbook, sgis, admin)
    successors = historical_relations(workbook, pairs)
    require({s for s, _ in pairs} - sgis.keys() == {s for s, _ in successors.values()},
            "SGIS codes absent from the input differ from the documented split")
    direct = [(s, a, locator, "") for (s, a), locator in pairs.items() if s in sgis]
    historical = [(YONGSIN, a, locator, YONGSIN_SPLIT_DATE.isoformat())
                  for a, (_, locator) in successors.items()]
    rows = [
        dict(sgis_code=s, admin_dong_id=a, sgis_reference_date=SGIS_DATE.isoformat(),
             admin_reference_date=ADMIN_DATE.isoformat(),
             source_locator=f"{locator} [원본 기준 {WORKBOOK_DATE}, #79 10월 30일 코드·명칭 대조, 10월 변경내역 미대조]",
             effective_from=effective_from, effective_to="")
        for s, a, locator, effective_from in sorted(direct + historical)
    ]
    verified = official_pairs(rows, sgis, admin)
    require(len(direct) == 425 and len(historical) == 2 and
            {s for s, _ in verified} == sgis.keys() and {a for _, a in verified} == admin.keys(),
            "Expected complete coverage of 426 SGIS codes and 427 administrative codes")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--admin-master", type=Path, required=True)
    parser.add_argument("--sgis", type=Path, help="Optional when exactly one SGIS input exists")
    parser.add_argument("--output", type=Path, default=DATA / "storage/interim/region" /
                        "sgis_admin_official_mapping_20261001.csv")
    args = parser.parse_args()
    try:
        workbook_path = safe(DATA, relative(DATA, args.workbook))
        output = safe(DATA, relative(DATA, args.output))
        require(workbook_path.suffix.lower() == ".xlsx" and output.suffix == ".csv" and
                output.is_relative_to(DATA / "storage/interim/region"),
                "Use an XLSX workbook and a .csv output under data/storage/interim/region")
        _, sgis_table, _ = sgis_input(DATA, args.sgis)
        _, admin_table, _ = admin_input(DATA, args.admin_master)
        sgis = {row["sgis_code"]: row for row in sgis_table.select(
            ["sgis_code", "admin_dong_name", "reference_date"]).to_pylist()}
        admin = {row["admin_dong_id"]: row for row in admin_table.select(
            ["admin_dong_id", "sigungu_name", "eup_myeon_dong_name", "reference_date"]).to_pylist()}
        require(len(sgis_table) == len(sgis) == 426 and
                {row["reference_date"] for row in sgis.values()} == {SGIS_DATE},
                "Expected the 426-dong SGIS input dated 2025-06-30")
        require(len(admin_table) == len(admin) == 427 and
                {row["reference_date"] for row in admin.values()} == {ADMIN_DATE},
                "Expected the 427-dong #79 administrative master dated 2026-10-30")
        workbook = load_workbook(workbook_path, read_only=True, data_only=True)
        try:
            rows = mapping_rows(workbook, sgis, admin)
        finally:
            workbook.close()
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    except (KeyError, OSError, ValueError) as exc:
        parser.exit(1, f"Conversion failed: {exc}\n")
    print(f"{output} ({len(rows)} pairs)")


if __name__ == "__main__":
    main()
