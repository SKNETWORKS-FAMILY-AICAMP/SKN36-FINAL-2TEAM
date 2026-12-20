"""Station identities are operator+line+code, not physical interchange IDs."""
from collections import defaultdict
from data.handling.transport.handle_bus_network import key
from data.handling.transport.contracts import SCHEMAS

def build_rail(stations,emit):
    lines=defaultdict(list); fare_candidates=defaultdict(list)
    for s in stations: lines[(s["operator"],s["line_name"],s["source_version"])].append(s)
    for (op,line,version), group in sorted(lines.items()):
        lk=key("rail_line",op,line,version)
        emit("subway_line_master",lk,dict(operator=op,line_name=line,source_version=version,
             station_record_count=len(group)),[("subway_stations",s["record_id"]) for s in group])
        for s in group:
            sk=key("rail_station",op,line,s["station_code"],version)
            scope="SOURCE_SEOUL" if s["region_status"]=="IN_SCOPE" else "SCOPE_REVIEW"
            emit("subway_station_master",sk,{**{c:s.get(c) for c in SCHEMAS["subway_station_master"].names},
                 "line_key":lk,"scope_status":scope,"source_record_id":s["record_id"]},
                 [("subway_stations",s["record_id"]),("subway_line_master",lk)])
            if scope=="SOURCE_SEOUL": fare_candidates[(s["station_code"],s["station_name"])].append(sk)
            # Only source declaration; do not create rail graph edges from name or station code order.
            targets=sorted({x.strip() for x in (s["transfer_lines_raw"] or "").split(",") if x.strip() and x.strip()!="-"})
            for target in targets:
                emit("subway_transfer_declaration",key("transfer_declaration",sk,target),
                     dict(station_key=sk,target_line_raw=target,transfer_available_raw=s["transfer_available_raw"],
                          connection_status="DECLARED_NOT_LINKED",source_record_id=s["record_id"]),
                     [("subway_stations",s["record_id"]),("subway_station_master",sk)])
    return fare_candidates
