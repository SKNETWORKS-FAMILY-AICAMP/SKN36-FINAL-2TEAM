"""Verify SGIS–MOIS code relationships and eligible Seoul boundaries (DH-064)."""

import json
import re
from collections import Counter, defaultdict
from datetime import date

import shapely
from pyproj import CRS, Transformer
from shapely.strtree import STRtree

from data.common.promotion import digest, require
from data.common.validation import validate_rows


AREA_CRS = 5179
GEOGRAPHIC_CRS = 4326
YONGSIN = "11060810"
YONGSIN_SUCCESSORS = {"1123051500", "1123053300"}
YONGSIN_SPLIT_DATE = date(2025, 7, 1)
PROVISIONAL_BOUNDARY_DATE = "UNVERIFIED_BOUNDARY_EFFECTIVE_DATE"


def index_regions(table, key, system, *, polygons=False):
    rows = table.to_pylist()
    id_column = "handled_record_id" if "handled_record_id" in table.column_names else "record_id"
    geo = None
    if polygons:
        geo = json.loads((table.schema.metadata or {}).get(b"geo", b"{}"))
        info = geo.get("columns", {}).get("geometry", {})
        require(geo.get("primary_column") == "geometry" and info.get("encoding") == "WKB"
                and info.get("crs"), f"Missing explicit GeoParquet CRS/WKB for {key}")
        geo = CRS.from_user_input(info["crs"])
        require(geo.is_projected or geo.is_geographic, f"Unsupported CRS for {key}")
    checked = validate_rows(rows, not_null=(key, id_column, "reference_date", "region_code_version"),
                            primary_key=(key,), types={key: str, id_column: str, "reference_date": date},
                            allowed={"region_code_system": {system}}, dates=("reference_date",))
    require(checked["status"] == "PASS", f"Invalid {key} input: {checked['errors']}")
    require(len({row[id_column] for row in rows}) == len(rows), f"Duplicate {key} record identity")
    require(len({(row["reference_date"], row["region_code_version"]) for row in rows}) == 1,
            f"Mixed {key} editions")
    pattern = re.compile(r"11[0-9]{6}" if key == "sgis_code" else r"11[0-9]{8}")
    transformer = Transformer.from_crs(geo, AREA_CRS, always_xy=True) if polygons else None
    to_geo = Transformer.from_crs(geo, GEOGRAPHIC_CRS, always_xy=True) if polygons else None
    index = {}
    for row in sorted(rows, key=lambda r: r[key]):
        code = row[key]
        require(pattern.fullmatch(code) and row["region_code_system"] == system
                and row.get("region_status", "IN_SCOPE") == "IN_SCOPE", f"Invalid Seoul {key}: {code}")
        if not polygons:
            require(row.get("region_level") == "EUP_MYEON_DONG", f"Unexpected administrative level: {code}")
        entry = {**row, "source_id": row[id_column]}
        if polygons:
            geometry = shapely.from_wkb(row["geometry"])
            require(geometry is not None and geometry.geom_type in {"Polygon", "MultiPolygon"}
                    and not geometry.is_empty and geometry.is_valid, f"Invalid boundary geometry: {code}")
            projected = shapely.transform(geometry, transformer.transform, interleaved=False)
            geographic = shapely.transform(geometry, to_geo.transform, interleaved=False)
            require(projected.is_valid and projected.area > 0 and geographic.is_valid,
                    f"Invalid transformed boundary: {code}")
            minx, miny, maxx, maxy = geographic.bounds
            require(-180 <= minx <= maxx <= 180 and -90 <= miny <= maxy <= 90,
                    f"Invalid geographic bounds: {code}")
            entry.update(area_geometry=projected, boundary_wkb=geographic.wkb)
        index[code] = entry
    return index, id_column


def official_pairs(rows, sgis, admin):
    pairs = {}
    for row in rows:
        s, a = row.get("sgis_code"), row.get("admin_dong_id")
        require(s in sgis and a in admin, f"Official reference not found: {s}/{a}")
        require(row.get("sgis_reference_date") == sgis[s]["reference_date"].isoformat()
                and row.get("admin_reference_date") == admin[a]["reference_date"].isoformat(),
                f"Official reference date mismatch: {s}/{a}")
        locator = row.get("source_locator", "").strip()
        require(bool(locator), f"Missing official source locator: {s}/{a}")
        require((s, a) not in pairs, f"Duplicate official pair: {s}/{a}")
        start = date.fromisoformat(row["effective_from"]) if row.get("effective_from") else None
        end = date.fromisoformat(row["effective_to"]) if row.get("effective_to") else None
        as_of = admin[a]["reference_date"]
        require((start is None or start <= as_of) and (end is None or as_of <= end),
                f"Official relationship not effective on the administrative reference date: {s}/{a}")
        pairs[s, a] = {"source_locator": locator, "effective_from": start, "effective_to": end}
    return pairs


def overlaps(left, right):
    if not right:
        return
    codes = list(right)
    tree = STRtree([right[code]["area_geometry"] for code in codes])
    for s, source in left.items():
        for i in sorted(tree.query(source["area_geometry"], predicate="intersects")):
            a = codes[i]
            target = right[a]
            area = source["area_geometry"].intersection(target["area_geometry"]).area
            if area > 0:
                yield s, a, area


POINT_ASSIGNMENT_RULE = "SINGLE_COVERING_POLYGON_STRICT_INTERIOR"


def assign_admin_points(boundaries, points):
    """Assign WGS84 point geometries against the complete release, without boundary tie breaks."""
    codes = [row["admin_dong_id"] for row in boundaries]
    require(len(codes) == len(set(codes)) and codes, "Expected one release boundary per administrative code")
    geometries = shapely.from_wkb([row["geometry"] for row in boundaries])
    tree = STRtree(geometries)
    for point in points:
        if point is None or point.geom_type != "Point" or point.is_empty or not point.is_valid:
            yield None, "INVALID_POINT"
            continue
        candidates = tree.query(point, predicate="covered_by")
        if len(candidates) != 1:
            yield None, "AMBIGUOUS" if len(candidates) else "OUTSIDE"
            continue
        i = candidates[0]
        yield (codes[i], "MATCHED") if geometries[i].contains(point) else (None, "ON_BOUNDARY")


def build_mapping(sgis, admin, official, admin_boundaries, *, boundary_snapshot=None):
    for code, boundary in admin_boundaries.items():
        require(code in admin and (boundary["reference_date"], boundary["region_code_version"]) ==
                (admin[code]["reference_date"], admin[code]["region_code_version"]),
                f"Administrative boundary does not match the code edition: {code}")
    sgis_date = next(iter(sgis.values()))["reference_date"]
    admin_date = next(iter(admin.values()))["reference_date"] if admin else None
    split_applies = (YONGSIN in sgis and admin_date is not None and
                     sgis_date < YONGSIN_SPLIT_DATE <= admin_date and YONGSIN_SUCCESSORS <= admin.keys())

    # Only same-date geometry can introduce spatial candidates without an official relation.
    intersections = {(s, a): area for s, a, area in overlaps(sgis, admin_boundaries)}
    spatial = set(intersections) if sgis_date == (boundary_snapshot or admin_date) else set()
    sgis_degree = Counter(s for s, _ in spatial)
    admin_degree = Counter(a for _, a in spatial)
    verified_sgis = {s for s, _ in official}
    admin_topology_conflicts = {(a, b) for a, b, _ in overlaps(admin_boundaries, admin_boundaries) if a < b}
    bad_boundaries = {code for pair in admin_topology_conflicts for code in pair}
    sgis_topology_conflicts = {(a, b) for a, b, _ in overlaps(sgis, sgis) if a < b}
    bad_sgis_boundaries = {code for pair in sgis_topology_conflicts for code in pair}
    pairs = {}
    for s, a in sorted(official.keys() | spatial):
        source, target = sgis[s], admin_boundaries.get(a)
        same_footprint = bool(target and source["area_geometry"].equals(target["area_geometry"]))
        if (s, a) in official:
            method, status = "OFFICIAL_CODE_RELATION", "MATCHED"
        elif (s not in verified_sgis and same_footprint and sgis_degree[s] == admin_degree[a] == 1
              and a not in bad_boundaries and s not in bad_sgis_boundaries):
            method, status = "SAME_DATE_EQUAL_GEOMETRY", "MATCHED"
        else:
            method, status = "SPATIAL_CANDIDATE", (
                "MULTIPLE_CANDIDATES" if sgis_degree[s] > 1 or admin_degree[a] > 1 else "UNVERIFIED"
            )
        overlap = None
        if target is not None:
            numerator = intersections.get((s, a), 0.0)
            denominator = source["area_geometry"].area
            require(0 <= numerator <= denominator * (1 + 1e-12), f"Invalid overlap: {s}/{a}")
            overlap = min(numerator / denominator, 1.0)
        reason = ("BOUNDARY_TOPOLOGY_CONFLICT" if a in bad_boundaries or s in bad_sgis_boundaries else
                  "ADMIN_BOUNDARY_UNAVAILABLE" if target is None else
                  "NO_POSITIVE_OVERLAP" if overlap == 0 else None)
        pairs[s, a] = {"mapping_method": method, "mapping_status": status,
                      "spatial_reason": reason, "overlap_share": overlap, **official.get((s, a), {})}

    candidates_by_sgis = Counter(s for s, _ in pairs)
    matched_by_sgis = Counter(s for (s, _), r in pairs.items() if r["mapping_status"] == "MATCHED")
    matched_by_admin = Counter(a for (_, a), r in pairs.items() if r["mapping_status"] == "MATCHED")
    rows, boundaries = [], {}
    for s in sgis:
        if not candidates_by_sgis[s]:
            status = "UNVERIFIED"
            reason = "NO_VERIFIED_RELATION_EVIDENCE"
            if s == YONGSIN and split_applies:
                status = "MULTIPLE_CANDIDATES"
                reason = "POST_SPLIT_BOUNDARIES_REQUIRED"
            elif admin_boundaries:
                if sgis_date != admin_date:
                    status, reason = "TIME_MISMATCH", "BOUNDARY_REFERENCE_DATE_MISMATCH"
                elif admin_boundaries.keys() == admin.keys():
                    status, reason = "UNMATCHED", "NO_POSITIVE_OVERLAP"
                else:
                    reason = "ADMIN_BOUNDARY_COVERAGE_INCOMPLETE"
            pairs[s, None] = {"mapping_method": "NONE", "mapping_status": status,
                              "spatial_reason": reason, "overlap_share": None}

    for (s, a), info in sorted(pairs.items()):
        source, target = sgis[s], admin.get(a)
        shape = admin_boundaries.get(a)
        matched = info["mapping_status"] == "MATCHED"
        is_unique = (matched and matched_by_sgis[s] == 1 and matched_by_admin[a] == 1
                     and not (s == YONGSIN and split_applies)
                     and info["spatial_reason"] not in {"NO_POSITIVE_OVERLAP", "BOUNDARY_TOPOLOGY_CONFLICT"})
        can_copy_sgis = (shape is None and is_unique and sgis_date == admin_date
                         and info["mapping_method"] == "OFFICIAL_CODE_RELATION")
        row = {
            "handled_record_id": digest([s, a, source["region_code_version"], target["region_code_version"] if target else None]),
            "sgis_code": s, "admin_dong_id": a if matched else None,
            "candidate_admin_dong_id": a if not matched else None,
            "sgis_code_system": source["region_code_system"],
            "admin_code_system": target["region_code_system"] if target else None,
            "sgis_code_version": source["region_code_version"],
            "admin_code_version": target["region_code_version"] if target else None,
            "sgis_reference_date": sgis_date, "admin_reference_date": admin_date,
            "mapping_method": info["mapping_method"], "mapping_status": info["mapping_status"],
            "spatial_reason": info["spatial_reason"], "overlap_share": info["overlap_share"],
            "source_locator": info.get("source_locator"), "effective_from": info.get("effective_from"),
            "effective_to": info.get("effective_to"),
        }
        rows.append(row)
        if matched and ((shape and (boundary_snapshot or
                                    (a not in bad_boundaries and info["overlap_share"] != 0))) or can_copy_sgis):
            geometry_source = shape or source
            boundary = boundaries.setdefault(a, {
                "handled_record_id": digest([a, target["region_code_version"],
                                             boundary_snapshot.isoformat() if boundary_snapshot else None, "boundary"]),
                "admin_dong_id": a, "region_code_version": target["region_code_version"],
                "admin_code_reference_date": target["reference_date"],
                "reference_date": boundary_snapshot or target["reference_date"],
                "boundary_version": boundary_snapshot.isoformat() if boundary_snapshot else
                geometry_source["region_code_version"],
                "geometry": geometry_source["boundary_wkb"], "geometry_source": "ADMIN_BOUNDARY" if shape else "SGIS",
                "mapping_record_ids": [],
            })
            boundary["mapping_record_ids"].append(row["handled_record_id"])

    cardinality_labels = {(False, False): "1:1", (False, True): "1:N", (True, False): "N:1", (True, True): "N:M"}
    cardinality = Counter(
        cardinality_labels[matched_by_admin[a] > 1, matched_by_sgis[s] > 1]
        for (s, a), info in pairs.items() if info["mapping_status"] == "MATCHED"
    )
    audit = {
        "sgis_reference_date": sgis_date.isoformat(),
        "admin_reference_date": admin_date.isoformat() if admin_date else None,
        "overlap_denominator": "SGIS polygon area", "area_epsg": AREA_CRS,
        "mapping_rows_by_status": dict(Counter(r["mapping_status"] for r in rows)),
        "matched_pairs_by_cardinality": {k: cardinality[k] for k in ("1:1", "1:N", "N:1", "N:M")},
        "sgis_coverage": {"matched": len(matched_by_sgis), "total": len(sgis),
                          "unmatched_codes": sorted(sgis.keys() - matched_by_sgis.keys())},
        "admin_coverage": {"matched": len(matched_by_admin), "total": len(admin),
                           "unmatched_codes": sorted(admin.keys() - matched_by_admin.keys())},
        "one_to_many_sgis": sorted(s for s, n in matched_by_sgis.items() if n > 1),
        "many_to_one_admin": sorted(a for a, n in matched_by_admin.items() if n > 1),
        "admin_boundary_overlap_pairs": sorted(admin_topology_conflicts),
        "sgis_boundary_overlap_pairs": sorted(sgis_topology_conflicts),
        "admin_boundary_output_count": len(boundaries),
        "admin_boundary_uncovered_codes": sorted(admin.keys() - boundaries.keys()),
        "yongsin_split": {"historical_sgis_code": YONGSIN, "successor_admin_codes": sorted(YONGSIN_SUCCESSORS),
                          "split_date": YONGSIN_SPLIT_DATE.isoformat(),
                          "verified_successor_boundaries": sorted(YONGSIN_SUCCESSORS & boundaries.keys())}
        if split_applies else None,
    }
    return rows, [boundaries[a] for a in sorted(boundaries)], audit
