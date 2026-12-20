"""Normalize explicit fare records and optionally reviewed CSV rule snapshots."""
import csv
from datetime import date
import pyarrow as pa
from data.common.manifest import sha256_file
from data.common.promotion import require
from data.handling.transport.handle_bus_network import key
from data.handling.transport.contracts import SCHEMAS, S,I,F,B,D

BOOLEAN=set("""distance_surcharge_single_ride early_discount_cutoff_exclusive early_discount_first_ride_only early_discount_card_only integrated_transfer_eligible historical_night_to_night_transfer_eligible night_to_other_bus_transfer_eligible night_to_subway_transfer_eligible includes_eligible_metropolitan_bus cap_at_sum_of_standalone_fares night_end_exclusive card_required same_card_required boarding_tag_required alighting_tag_required same_route_transfer_allowed same_vehicle_transfer_allowed cap_bus_only_applies rail_internal_transfer_counts_as_boarding""".split())
INTEGER=set("""max_usage_min max_usage_seconds historical_night_to_night_window_seconds base_distance_km extra_distance_step_km adult_extra_fare_krw youth_extra_fare_krw child_extra_fare_krw normal_transfer_window_min night_transfer_window_min max_transfers max_boardings base_distance_m extra_distance_step_m normal_transfer_window_seconds night_transfer_window_seconds transfer_rule_selection_priority""".split())
DATES=set("checked_date historical_night_to_night_source_date base_fare_effective_from effective_from effective_to".split())
REQUIRED={"bus_fare_rule":set("region bus_type bus_type_code transfer_rule_id quality_status source_record_id source_version checked_date".split())|{"max_usage_min","max_usage_seconds","early_discount_rate"},
          "integrated_transfer_rule":set("region transfer_rule_id quality_status source_record_id source_version checked_date base_distance_km base_distance_m extra_distance_step_km extra_distance_step_m max_transfers max_boardings normal_transfer_window_min normal_transfer_window_seconds night_transfer_window_min night_transfer_window_seconds".split())}

def read_rules(path,name):
    with path.open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f); fields=reader.fieldnames or []
        require(len(fields)==len(set(fields)) and REQUIRED[name]<=set(fields)
                and not set(fields)&{"handled_record_id","source_csv_row","source_csv_sha256"}, f"{name}: unexpected column contract")
        def typ(c): return B if c in BOOLEAN else I if c in INTEGER else D if c in DATES else F if c=="early_discount_rate" else S
        schema=pa.schema([pa.field("handled_record_id",S,nullable=False)]+[pa.field(c,typ(c)) for c in fields]+
                         [pa.field("source_csv_row",I),pa.field("source_csv_sha256",S)])
        records=[]
        for n,row in enumerate(reader,2):
            require(None not in row and all(v is not None for v in row.values()),f"{name}: malformed CSV row {n}")
            r={}
            for c,v in row.items():
                v=v.strip()
                if not v: r[c]=None
                elif c in BOOLEAN:
                    require(v in {"TRUE","FALSE"}, f"{name}: invalid bool {c}"); r[c]=v=="TRUE"
                elif c in INTEGER:
                    r[c]=int(v); require(r[c]>=0,f"{name}: negative {c}")
                elif c in DATES: r[c]=date.fromisoformat(v)
                elif c=="early_discount_rate":
                    r[c]=float(v); require(0<=r[c]<=1,f"{name}: invalid discount")
                else: r[c]=v
            require(r["region"]=="서울" and r["source_record_id"] and r["source_version"], f"{name}: missing provenance or wrong scope")
            require(not(r.get("effective_from") and r.get("effective_to") and r["effective_from"]>r["effective_to"]), f"{name}: reversed effective dates")
            for a,b,scale in [("max_usage_min","max_usage_seconds",60),("base_distance_km","base_distance_m",1000),
                              ("extra_distance_step_km","extra_distance_step_m",1000),("normal_transfer_window_min","normal_transfer_window_seconds",60),
                              ("night_transfer_window_min","night_transfer_window_seconds",60)]:
                if r.get(a) is not None and r.get(b) is not None: require(r[a]*scale==r[b],f"{name}: unit mismatch {a}")
            if name=="integrated_transfer_rule":
                require(r["max_boardings"]==r["max_transfers"]+1 and r["extra_distance_step_m"]>0, f"{name}: inconsistent transfer counts or step")
            r["source_csv_row"]=n; records.append(r)
        require(records and len({r["source_record_id"] for r in records})==len(records),f"{name}: no rows or duplicated source IDs")
        checksum=sha256_file(path)
        for r in records:r["source_csv_sha256"]=checksum
    return schema,records

def build_fares(bus,rail,rail_candidates,emit,rule_paths,schemas):
    rule_index={}; transfer_index={}
    if rule_paths:
        for name in ("integrated_transfer_rule","bus_fare_rule"):
            path=rule_paths[name]; schemas[name],rows=read_rules(path,name)
            for row in rows:
                k=key(name,row["source_record_id"],row["source_csv_sha256"])
                lineage=[(name+"_csv",None)]
                if name=="integrated_transfer_rule":
                    rule_id=row["transfer_rule_id"]
                    require(rule_id and rule_id not in transfer_index,"Duplicate transfer rule ID")
                    transfer_index[rule_id]=k
                else:
                    require(row["bus_type"] and row["bus_type_code"] and row["bus_type"] not in rule_index,"Duplicate/missing bus type")
                    rule_index[row["bus_type"]]=(row["bus_type_code"],k)
                    if row["transfer_rule_id"] is not None:
                        require(row["transfer_rule_id"] in transfer_index,"Unknown transfer rule ID")
                        lineage.append(("integrated_transfer_rule",transfer_index[row["transfer_rule_id"]]))
                emit(name,k,row,lineage)
    for row in bus:
        code,rk=rule_index.get(row["transport_mode"],(None,None))
        emit("bus_base_fare",key("bus_fare",row["record_id"]),
             {**{c:row.get(c) for c in SCHEMAS["bus_base_fare"].names},
              "bus_type_code":code,"rule_key":rk,"rule_link_status":"TYPE_LABEL_LINK_REVIEW" if rk else "RULE_NOT_AVAILABLE",
              "source_record_id":row["record_id"]},
             [("bus_fare",row["record_id"])]+([("bus_fare_rule",rk)] if rk else []))
    for row in rail:
        deps=rail_candidates.get((row["departure_station_code"],row["departure_station_name"]),[])
        arrs=rail_candidates.get((row["arrival_station_code"],row["arrival_station_name"]),[])
        dep=deps[0] if len(deps)==1 else None; arr=arrs[0] if len(arrs)==1 else None
        emit("subway_fare_observation",key("rail_fare",row["record_id"]),
             {**{c:row.get(c) for c in SCHEMAS["subway_fare_observation"].names},
              "departure_station_candidate_key":dep,"arrival_station_candidate_key":arr,
              "endpoint_status":"CODE_NAME_CANDIDATES_REVIEW" if dep and arr else "UNRESOLVED_ENDPOINT",
              "coverage_status":"OBSERVED_OD_SAMPLE_ONLY","source_record_id":row["record_id"]},
             [("subway_fare",row["record_id"])]+[("subway_station_master",k) for k in sorted({dep,arr}-{None})])
