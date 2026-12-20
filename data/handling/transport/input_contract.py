"""Only read a specifically selected, full preprocessing run and verified sidecars."""
from pathlib import Path
import pyarrow.parquet as pq
from data.common.manifest import read_json, file_entry
from data.common.promotion import require, token, safe
from data.handling.transport.contracts import INPUTS

KEYS = {"bus_stops": ("stop_id",), "bus_routes": ("route_id","stop_sequence"),
        "subway_stations": ("operator","line_name","station_code"),
        "bus_fare": ("region_name","transport_mode","passenger_type","effective_from"),
        "subway_fare": ("departure_station_code","arrival_station_code","reference_date")}
REQUIRED = {
 "bus_stops": "stop_id stop_name mobile_stop_code city_code_raw city_name operator lat lon coordinate_status reference_date",
 "bus_routes": "route_id route_name stop_id stop_name ars_id stop_sequence lat lon coordinate_status reference_period",
 "subway_stations": "operator line_name station_code station_name station_name_en lat lon coordinate_status road_address parcel_address region_status opened_date closed_date reference_date transfer_available_raw transfer_lines_raw up_distance_raw down_distance_raw",
 "bus_fare": "region_name transport_mode passenger_type card_fare_won cash_fare_won early_fare_won effective_from source_url",
 "subway_fare": "departure_station_code departure_station_number departure_station_name arrival_station_code arrival_station_number arrival_station_name distance_raw distance_m reference_date adult_card_fare_won adult_cash_fare_won adult_additional_fare_won adult_discount_fare_won youth_card_fare_won youth_cash_fare_won youth_additional_fare_won youth_discount_fare_won child_card_fare_won child_cash_fare_won child_additional_fare_won child_discount_fare_won commuter_pass_fare_won climate_card_ride_raw climate_card_alight_raw transfer_condition_raw",
}
def load_inputs(root, run):
    run = token(run)
    base = safe(root, f"storage/interim/transport/d06_d07_d08/runs/{run}")
    run_summary = safe(root, f"storage/interim/_runs/d06_d07_d08/{run}/run_summary.json")
    summary = read_json(run_summary)
    require(summary.get("run_id")==run and summary.get("limited_test") is None
            and set(INPUTS) <= set(summary.get("written", []))
            and not (set(INPUTS) & set(summary.get("errors", {}))), "Incomplete or limited preprocessing run")
    rows, sources, evidence, manifests = {}, {}, [run_summary], {}
    for name in INPUTS:
        folder = base/name
        path = folder/f"{name}_cleaned.parquet"
        m, s, v = [read_json(folder/f) for f in ("manifest.json","schema.json","validation_report.json")]
        require(all(x.get("dataset_id")==name for x in (m,s,v)), f"{name}: dataset mismatch")
        require(m.get("run_id")==run and m.get("limit") is None and v.get("limited_test") is None
                and m.get("status") in {"success","partial"} and v.get("result") in {"PASS","WARNING"}
                and v.get("reconciliation_difference")==0, f"{name}: invalid preprocessing status")
        files = {f["path"]: f for f in m.get("files",[])}
        for p in (path, folder/"schema.json", folder/"validation_report.json"):
            require(p.name in files and file_entry(p,folder)==files[p.name], f"{name}: manifest hash mismatch {p.name}")
        table = pq.ParquetFile(path).read()
        require(set(table.column_names)==set(s["output_columns"]), f"{name}: schema mismatch")
        require(set(REQUIRED[name].split()+["record_id","source_version","quality_status","source_dataset_id"]) <= set(table.column_names), f"{name}: missing fields")
        require(len(table)==v["accepted"]==v["output_records"] and len(table)>0, f"{name}: count mismatch")
        require(v["input_records"]==sum(v[k] for k in ("accepted","rejected","duplicate","out_of_scope")), f"{name}: source count mismatch")
        records = table.to_pylist()
        keys = [tuple(r[k] for k in KEYS[name]) for r in records]
        require(all(all(x is not None and x!="" for x in k) for k in keys) and len(set(keys))==len(keys), f"{name}: duplicate/empty natural key")
        require(len({r["record_id"] for r in records})==len(records) and all(
            r["record_id"] and r["source_version"]==m["source_version"] and r["source_dataset_id"]==name
            and r["quality_status"] in {"PASS","WARNING"} for r in records), f"{name}: source lineage invalid")
        rows[name]=records; sources[name]=path; manifests[name]=m
        evidence += [path, *(folder/f for f in ("manifest.json","schema.json","validation_report.json"))]
    return rows, sources, evidence, manifests
