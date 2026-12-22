"""Prepare provisional DH-064 boundary evidence from the local Seoul shapefile ZIP."""

import argparse
import json
from datetime import date
from io import BytesIO
from math import isclose
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq
import shapefile
import shapely
from pyproj import CRS
from shapely import make_valid
from shapely.geometry import shape

from data.common.manifest import file_entry, write_json_atomic
from data.common.promotion import DATA, digest, lock, require, safe, verify
from data.handling.region.run_sgis_admin_mapping import admin_input, relative
from data.integration import map_sgis_admin_dongs as mapping
from data.preprocessing.preprocess_seoul_sgis_boundary import geo_column


LAYER = "11000/TL_SCCO_GEMD"
SOURCE_CRS = CRS.from_epsg(5179)
CODE_DATE = date(2026, 10, 30)
DATE_STATUS = mapping.PROVISIONAL_BOUNDARY_DATE
DEFAULT_OUTPUT = DATA / "storage/interim/region/seoul_admin_boundary_gemd_provisional.parquet"


def dbf_update_observation(header, zip_year):
    require(len(header) >= 4, "GEMD DBF date header is incomplete")
    year_byte, month, day = header[1:4]
    update_date = None
    if year_byte in {zip_year % 100, zip_year - 1900}:
        try:
            update_date = date(zip_year, month, day).isoformat()
        except ValueError:
            pass
    return {
        "dbf_last_update_date_raw": list(header[1:4]),
        "dbf_last_update_date": update_date,
        "dbf_last_update_date_status": "MATCHED_ZIP_YEAR" if update_date else "UNRESOLVED",
    }


def read_shapes(path, admin):
    rows, repairs = [], []
    with ZipFile(path) as archive:
        members = {ext: f"{LAYER}.{ext}" for ext in ("shp", "shx", "dbf")}
        require(all(archive.namelist().count(name) == 1 for name in members.values()),
                "Expected exactly one Seoul GEMD SHP/SHX/DBF set")
        if f"{LAYER}.prj" in archive.namelist():
            require(CRS.from_wkt(archive.read(f"{LAYER}.prj").decode("utf-8")).equals(SOURCE_CRS),
                    "PRJ conflicts with the GEMD source CRS")
            crs_basis = "ARCHIVE_PRJ"
        else:
            crs_basis = "JUSO_GEMD_PRODUCT_SPECIFICATION"
        parts = {ext: archive.read(name) for ext, name in members.items()}
        # DBF last-update and ZIP entry timestamps are packaging evidence, not legal effective dates.
        timestamps = {name: list(archive.getinfo(name).date_time) for name in members.values()}
        observed = {
            **dbf_update_observation(parts["dbf"], timestamps[members["dbf"]][0]),
            "zip_entry_timestamps": timestamps,
            "effective_date": None,
            "effective_date_status": DATE_STATUS,
            "crs_basis": crs_basis,
        }
        with shapefile.Reader(**{ext: BytesIO(data) for ext, data in parts.items()}, encoding="cp949") as reader:
            require({"EMD_CD", "EMD_KOR_NM"} <= {field[0] for field in reader.fields},
                    "Required GEMD fields are missing")
            seen = set()
            for number, item in enumerate(reader.iterShapeRecords(), 1):
                code = item.record["EMD_CD"].strip()
                name = item.record["EMD_KOR_NM"].strip()
                require(code in admin and code not in seen and name == admin[code]["eup_myeon_dong_name"],
                        f"GEMD code/name differs from #79 or is duplicated: {code}/{name}")
                seen.add(code)
                geometry = shape(item.shape.__geo_interface__)
                repaired = not geometry.is_valid
                if repaired:
                    reason = shapely.is_valid_reason(geometry)
                    before = geometry.area
                    geometry = make_valid(geometry, method="structure", keep_collapsed=False)
                    require(isclose(before, geometry.area, rel_tol=1e-10, abs_tol=1e-6),
                            f"GEMD repair changes the area materially: {code}")
                    repairs.append(dict(admin_dong_id=code, source_row_number=number, issue=reason,
                                        method="GEOS_MAKE_VALID_STRUCTURE", original_area_m2=before,
                                        repaired_area_m2=geometry.area))
                require(geometry.geom_type in {"Polygon", "MultiPolygon"} and geometry.is_valid
                        and not geometry.is_empty and geometry.area > 0, f"Invalid polygon: {code}")
                rows.append(dict(
                    admin_dong_id=code, admin_dong_name=name, source_row_number=number,
                    region_status="IN_SCOPE", region_code_system="MOIS_ADMIN_DONG",
                    reference_date=CODE_DATE, region_code_version=admin[code]["region_code_version"],
                    geometry=geometry.wkb,
                    geometry_status="REPAIRED" if repaired else "VALID",
                ))
            require(seen == admin.keys() and len(seen) == 427, "GEMD codes must cover all 427 #79 codes")
    return sorted(rows, key=lambda row: row["admin_dong_id"]), repairs, observed


def prepare(zip_path, master_path, output, root):
    master_path, master_table, sidecars = admin_input(root, master_path)
    admin, _ = mapping.index_regions(master_table, "admin_dong_id", "MOIS_ADMIN_DONG")
    require(all(row["reference_date"] == CODE_DATE for row in admin.values()), "Expected the 2026-10-30 master")
    evidence = [file_entry(path, root) for path in (zip_path, master_path, *sidecars)]
    rows, repairs, observed = read_shapes(zip_path, admin)
    for row in rows:
        row["record_id"] = digest([evidence[0]["sha256"], LAYER, row["source_row_number"]])
    geo = {"version": "1.1.0", "primary_column": "geometry",
           "columns": {"geometry": geo_column(rows, "geometry", SOURCE_CRS, shapely)}}
    provenance = dict(
        status=DATE_STATUS, code_reference_date=CODE_DATE.isoformat(),
        reference_date_meaning="MATCHED_ADMIN_CODE_EDITION_ONLY",
        source_zip=evidence[0], layer=LAYER, source_observations=observed,
    )
    table = pa.Table.from_pylist(rows).replace_schema_metadata({
        b"geo": json.dumps(geo, sort_keys=True).encode(),
        b"dh064_boundary_provenance": json.dumps(provenance, sort_keys=True).encode(),
    })
    indexed, _ = mapping.index_regions(table, "admin_dong_id", "MOIS_ADMIN_DONG", polygons=True)
    overlaps = [dict(left_code=a, right_code=b, overlap_area_m2=area)
                for a, b, area in mapping.overlaps(indexed, indexed) if a < b]
    overlap_codes = sorted({item[key] for item in overlaps for key in ("left_code", "right_code")})
    report = dict(
        status="WARNING", inputs=evidence, provenance=provenance, row_count=len(rows),
        repair_count=len(repairs), repairs=repairs, overlaps=overlaps, overlap_pair_count=len(overlaps),
        overlap_quarantined_codes=overlap_codes, overlap_policy="PRESERVE_GEOMETRY_EXCLUDE_FROM_VERIFIED_BOUNDARIES",
        successor_codes_present=sorted(mapping.YONGSIN_SUCCESSORS & indexed.keys()),
    )
    audit_id = digest([evidence, output.relative_to(root).as_posix()])[:16]
    audit_path = root / "validation/region_master/preprocessing" / f"admin_boundaries_{audit_id}.json"
    with lock(output.parent):
        require(not output.exists(), f"Output already exists: {output}")
        with NamedTemporaryFile(dir=output.parent, suffix=".parquet", delete=False) as temp:
            temp_path = Path(temp.name)
        try:
            pq.write_table(table, temp_path, compression="zstd")
            require(pq.ParquetFile(temp_path).read().equals(table, check_metadata=True), "GeoParquet round trip failed")
            verify(root, evidence)
            report["output"] = {**file_entry(temp_path, root), "path": output.relative_to(root).as_posix()}
            write_json_atomic(audit_path, report)
            temp_path.replace(output)
        finally:
            temp_path.unlink(missing_ok=True)
    return audit_path, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--admin-master", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    try:
        source = safe(DATA, relative(DATA, args.zip))
        output = safe(DATA, relative(DATA, args.output))
        require(source.suffix.lower() == ".zip" and source.is_relative_to(DATA / "storage/raw")
                and output.suffix.lower() == ".parquet" and output.is_relative_to(DATA / "storage/interim/region"),
                "Use a raw ZIP and a new Parquet path under storage/interim/region")
        audit, report = prepare(source, args.admin_master, output, DATA)
    except (ValueError, OSError, BadZipFile, shapefile.ShapefileException) as exc:
        parser.exit(1, f"Boundary preparation failed: {exc}\n")
    print(f"{output} ({report['row_count']} provisional boundaries)")
    print(f"{audit} ({report['repair_count']} repairs, {report['overlap_pair_count']} overlap pairs)")


if __name__ == "__main__":
    main()
