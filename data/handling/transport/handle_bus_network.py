"""Retain both ID systems. Route sequence FK is native; cross-source matches are candidates."""
from collections import defaultdict
import math
from data.common.promotion import digest
from data.handling.transport.contracts import SCHEMAS

def key(kind,*values):
    return digest([kind,*values])

def ars_code(value):
    # Comparison only: preserve source text including leading zeroes in outputs.
    return value.zfill(5) if value and value.isascii() and value.isdigit() and len(value)<=5 else None

def distance(a,b):
    if a.get("coordinate_status")!="VALID" or b.get("coordinate_status")!="VALID": return None
    if any(x is None for x in (a["lat"],a["lon"],b["lat"],b["lon"])): return None
    p,q=math.radians(a["lat"]),math.radians(b["lat"])
    d=math.radians(b["lon"]-a["lon"]); h=math.sin((q-p)/2)**2+math.cos(p)*math.cos(q)*math.sin(d/2)**2
    return 6371008.8*2*math.asin(math.sqrt(min(1,max(0,h))))

def build_bus(stops,routes,emit):
    by_ars=defaultdict(list); by_suffix=defaultdict(list); by_route=defaultdict(list); by_node=defaultdict(list)
    national={}
    for s in stops:
        k=key("national_stop",s["stop_id"],s["source_version"]); national[s["stop_id"]]=k
        emit("bus_stop_master",k,{**{c:s.get(c) for c in SCHEMAS["bus_stop_master"].names},
             "source_record_id":s["record_id"],"scope_status":"SOURCE_SEOUL_CITY_CODE"},[("bus_stops",s["record_id"])])
        if ars_code(s["mobile_stop_code"]): by_ars[ars_code(s["mobile_stop_code"])].append(s)
        if len(s["stop_id"])>3 and s["stop_id"][:3].isalpha(): by_suffix[s["stop_id"][3:]].append(s)
    for r in routes:
        by_route[r["route_id"]].append(r); by_node[r["stop_id"]].append(r)
    route_keys={}; node_keys={}
    for rid, group in sorted(by_route.items()):
        first=group[0]; k=key("seoul_route",rid,first["source_version"]); route_keys[rid]=k
        names=sorted({x["route_name"] for x in group if x["route_name"]})
        seq=sorted(x["stop_sequence"] for x in group)
        emit("bus_route_master",k,dict(route_id=rid,route_name=names[0] if len(names)==1 else None,
             source_version=first["source_version"],reference_period=first["reference_period"],
             stop_count=len(seq),sequence_gap_count=seq[-1]-seq[0]+1-len(seq),
             name_status="CONSISTENT" if len(names)==1 else "REVIEW_REQUIRED"),
             [("bus_routes",x["record_id"]) for x in group])
    for node, group in sorted(by_node.items()):
        # No fabricated coordinate. deterministic observed row; variants remain reviewable.
        group=sorted(group,key=lambda x:x["record_id"]); first=group[0]
        k=key("seoul_node",node,first["source_version"]); node_keys[node]=k
        variants={(x["ars_id"],x["stop_name"],x["lat"],x["lon"],x["coordinate_status"]) for x in group}
        emit("bus_route_node_master",k,dict(node_id=node,ars_id=first["ars_id"],stop_name=first["stop_name"],
             lat=first["lat"],lon=first["lon"],coordinate_status=first["coordinate_status"],
             source_version=first["source_version"],reference_period=first["reference_period"],
             observation_count=len(group),attribute_variant_count=len(variants),
             node_status="CONSISTENT" if len(variants)==1 else "CONFLICT_REVIEW",
             representative_record_id=first["record_id"]),[("bus_routes",x["record_id"]) for x in group])
        candidates={x["stop_id"]:x for x in by_suffix[node]}
        if ars_code(first["ars_id"]):
            candidates.update({x["stop_id"]:x for x in by_ars[ars_code(first["ars_id"])]})
        support=[]
        for sid,s in sorted(candidates.items()):
            suffix=sid[3:]==node and sid[:3].isalpha()
            ars=ars_code(first["ars_id"]) is not None and ars_code(first["ars_id"])==ars_code(s["mobile_stop_code"])
            name=first["stop_name"] is not None and first["stop_name"]==s["stop_name"]
            dist=distance(first,s)
            strong=suffix and ars and name and dist is not None and dist<=50 and len(variants)==1
            support.append((sid,s,suffix,ars,name,dist,strong))
        strong_count=sum(v[-1] for v in support)
        if not support:
            emit("bus_stop_crosswalk_candidate",key("crosswalk",k,None),
                 dict(route_node_key=k,node_id=node,candidate_count=0,mapping_status="UNMATCHED",
                 source_version_route=first["source_version"]),[("bus_route_node_master",k)])
        for sid,s,suffix,ars,name,dist,strong in support:
            status=("MULTIPLE_CORROBORATED_CANDIDATES" if strong_count>1 else "CORROBORATED_CANDIDATE") if strong else "WEAK_CANDIDATE"
            emit("bus_stop_crosswalk_candidate",key("crosswalk",k,national[sid]),
                 dict(route_node_key=k,stop_key=national[sid],node_id=node,national_stop_id=sid,
                      candidate_count=len(support),code_suffix_agrees=suffix,ars_agrees=ars,name_agrees=name,
                      distance_m=dist,mapping_status=status,source_version_route=first["source_version"],
                      source_version_stop=s["source_version"]),
                 [("bus_route_node_master",k),("bus_stop_master",national[sid])])
    for r in routes:
        route=route_keys[r["route_id"]]; node=node_keys[r["stop_id"]]
        emit("bus_route_stop",key("route_stop",route,r["stop_sequence"]),
             {**{c:r.get(c) for c in SCHEMAS["bus_route_stop"].names},
              "route_key":route,"route_node_key":node,"node_id":r["stop_id"],"source_record_id":r["record_id"]},
             [("bus_routes",r["record_id"]),("bus_route_master",route),("bus_route_node_master",node)])
