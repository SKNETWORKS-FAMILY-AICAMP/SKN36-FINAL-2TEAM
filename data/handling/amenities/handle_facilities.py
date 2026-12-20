"""Keep all source observations; review candidates, not automated physical merges."""
import hashlib, json, math, re, unicodedata
from collections import defaultdict, Counter
import pyarrow.parquet as pq
from data.common.promotion import require
from data.handling.amenities.contracts import COMMON, EXTRA, CULTURE
from data.handling.amenities.classification import classify

DISTANCE_M=30.0
CELL=0.0005
def key(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def norm(s):
    # No transliteration, branch stripping or suffix stripping.
    return re.sub(r"[^\w]","",unicodedata.normalize("NFKC",s or "").casefold())

def norm_address(s):
    # Keep hyphens, digit boundaries and unit punctuation distinct.
    return " ".join(unicodedata.normalize("NFKC",s or "").casefold().split())

def distance(a,b):
    lat1,lat2=map(math.radians,(a["lat"],b["lat"]))
    dlat=lat2-lat1; dlon=math.radians(b["lon"]-a["lon"])
    x=math.sin(dlat/2)**2+math.cos(lat1)*math.cos(lat2)*math.sin(dlon/2)**2
    return 6371008.8*2*math.asin(min(1,math.sqrt(x)))

def facility(source,r,mapping):
    group,code,label,classification=classify(source,r,mapping)
    lat,lon=r["lat"],r["lon"]
    valid=(r["coordinate_status"]=="VALID" and r["source_crs"]=="EPSG:4326" and
           isinstance(lat,(float,int)) and isinstance(lon,(float,int)) and
           math.isfinite(lat) and math.isfinite(lon) and 33<=lat<=39 and 124<=lon<=132)
    scope="SOURCE_SEOUL" if r["region_status"]=="IN_SCOPE" and source not in CULTURE else "SCOPE_REVIEW"
    secondary=source=="stores" and (r["industry_minor_code"].startswith(("Q101","Q102")) or code=="PHARMACY")
    policy=("COORDINATE_REVIEW" if not valid else "SCOPE_REVIEW" if scope!="SOURCE_SEOUL"
            else "CLASSIFICATION_REVIEW" if classification=="REVIEW" else "SECONDARY_HEALTH_REVIEW" if secondary
            else "SOURCE_PREFERRED_REVIEW")
    return dict(handled_record_id=key("facility",source,r["facility_id"],r["source_version"]),
      source_dataset_id=source,source_record_id=r["record_id"],source_facility_id=r["facility_id"],source_version=r["source_version"],
      facility_name=r["facility_name"],branch_name=r.get("branch_name"),address=r["address"],
      road_address=r.get("road_address"),parcel_address=r.get("parcel_address"),floor_raw=r.get("floor_raw"),
      source_district=r.get("sigungu_name"),source_admin_dong_code_raw=r.get("admin_dong_code_raw"),
      admin_dong_id=None,source_reference_period=r["reference_period"],source_quality_status=r["quality_status"],
      source_crs=r["source_crs"],source_region_status=r["region_status"],scope_status=scope,
      coordinate_status="VALID" if valid else "COORDINATE_REVIEW",lat=lat if valid else None,lon=lon if valid else None,
      category_group=group,category_code=code,category_label=label,source_type_code=r.get("industry_minor_code",r.get("facility_type_code")),
      source_type_name=r.get("industry_minor_name",r.get("facility_type")),source_major_code=r.get("industry_major_code"),
      source_major_name=r.get("industry_major_name"),source_middle_code=r.get("industry_middle_code"),
      source_middle_name=r.get("industry_middle_name"),ksic_code=r.get("ksic_code"),
      classification_status=classification,count_policy=policy,duplicate_status="NO_CANDIDATE_OBSERVED",candidate_count=0)

def load_facilities(sources,mapping):
    rows=[]
    for source,path in sources.items():
        for batch in pq.ParquetFile(path).iter_batches(batch_size=20000,columns=COMMON+EXTRA[source]):
            rows.extend(facility(source,r,mapping) for r in batch.to_pylist())
    rows.sort(key=lambda r:r["handled_record_id"])
    return rows

def comparable(r):
    c=r["category_code"]
    if r["category_group"]=="HEALTH":
        if c=="PHARMACY":return "PHARMACY"
        if (r["source_dataset_id"]=="hospitals" or (r["source_type_code"] or "").startswith(("Q101","Q102"))):
            return "MEDICAL"
    return c

def find_candidates(rows):
    # Grid by normalized name and comparable class, not all-pairs. Exact-address
    # fallback also emits coordinate conflicts, without silently merging.
    grid,addresses=defaultdict(list),defaultdict(list)
    matches=[]
    for i,r in enumerate(rows):
        name=norm(r["facility_name"])
        if not name or r["coordinate_status"]!="VALID":continue
        prefix=(name,comparable(r))
        x,y=math.floor(r["lon"]/CELL),math.floor(r["lat"]/CELL)
        addr=norm_address(r["road_address"] or r["address"])
        near=set()
        for dx in (-1,0,1):
            for dy in (-1,0,1):near.update(grid.get((*prefix,x+dx,y+dy),()))
        if addr:near.update(addresses.get((*prefix,addr),()))
        for j in sorted(near):
            a=rows[j]
            d=distance(a,r)
            exact=bool(addr and addr==norm_address(a["road_address"] or a["address"]))
            if d>DISTANCE_M and not exact:continue
            branch=bool(norm(a["branch_name"]) and norm(r["branch_name"]) and norm(a["branch_name"])!=norm(r["branch_name"]))
            floor=bool(norm(a["floor_raw"]) and norm(r["floor_raw"]) and norm(a["floor_raw"])!=norm(r["floor_raw"]))
            cross=a["source_dataset_id"]!=r["source_dataset_id"]
            preferred=None
            if cross and "stores" in (a["source_dataset_id"],r["source_dataset_id"]):
                other=r["source_dataset_id"] if a["source_dataset_id"]=="stores" else a["source_dataset_id"]
                if other in ("hospitals","pharmacies"):preferred=other
            status=("BRANCH_OR_FLOOR_CONFLICT_REVIEW" if branch or floor else
                    "COORDINATE_CONFLICT_REVIEW" if d>DISTANCE_M else
                    "NAME_ADDRESS_COORDINATE_REVIEW" if exact else "NAME_COORDINATE_REVIEW")
            l,k=a["handled_record_id"],r["handled_record_id"]
            matches.append(dict(handled_record_id=key("candidate",l,k),left_facility_key=l,right_facility_key=k,
                left_source=a["source_dataset_id"],right_source=r["source_dataset_id"],match_status=status,
                preferred_source=preferred,reason="EXACT_NORMALIZED_NAME_COMPATIBLE_CATEGORY",
                distance_m=round(d,3),exact_address=exact,branch_conflict=branch,floor_conflict=floor))
            for q in (a,r):q["candidate_count"]+=1;q["duplicate_status"]="CANDIDATE_REVIEW"
        grid[(*prefix,x,y)].append(i)
        if addr:addresses[(*prefix,addr)].append(i)
    matches.sort(key=lambda r:r["handled_record_id"])
    return matches
