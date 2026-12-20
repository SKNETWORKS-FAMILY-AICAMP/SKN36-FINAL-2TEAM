"""Project proposal, not an official industry crosswalk; preserve every source leaf."""
import csv
from pathlib import Path
from data.common.promotion import require
from data.handling.amenities.contracts import CULTURE
MAJOR={"음식":"FOOD","소매":"RETAIL","과학·기술":"PROFESSIONAL","수리·개인":"PERSONAL",
       "교육":"EDUCATION","시설관리·임대":"BUSINESS_SERVICE","부동산":"REAL_ESTATE",
       "예술·스포츠":"LEISURE","보건의료":"HEALTH","숙박":"LODGING"}
OVERRIDE={
    "G20404":("RETAIL","SUPERMARKET","슈퍼마켓"),"G20405":("RETAIL","CONVENIENCE_STORE","편의점"),
    "G21501":("HEALTH","PHARMACY","약국"),"M11101":("PET","VETERINARY","동물병원"),
    "I21201":("FOOD","CAFE","카페"),"I21001":("FOOD","BAKERY","빵/도넛"),
    "R10307":("LEISURE","GYM","헬스장"),"S20901":("PERSONAL","LAUNDRY","세탁소"),
    "S20902":("PERSONAL","COIN_LAUNDRY","셀프 빨래방"),
    "R10202":("LEISURE","STUDY_CAFE","독서실/스터디 카페"),
}
MEDICAL={"의원":"CLINIC","치과의원":"DENTAL_CLINIC","한의원":"ORIENTAL_CLINIC",
         "병원":"HOSPITAL","종합병원":"GENERAL_HOSPITAL","상급종합":"TERTIARY_HOSPITAL",
         "요양병원":"NURSING_HOSPITAL","한방병원":"ORIENTAL_HOSPITAL","치과병원":"DENTAL_HOSPITAL",
         "정신병원":"PSYCHIATRIC_HOSPITAL","보건소":"PUBLIC_HEALTH_CENTER",
         "보건지소":"PUBLIC_HEALTH_BRANCH","조산원":"MIDWIFERY"}
MEDICAL_LABEL={v:k for k,v in MEDICAL.items()}

def store_category(major,code,label):
    if code in OVERRIDE:return OVERRIDE[code]
    if code.startswith("Q101"):
        c={"Q10101":"GENERAL_HOSPITAL","Q10102":"HOSPITAL","Q10103":"DENTAL_HOSPITAL",
           "Q10104":"ORIENTAL_HOSPITAL","Q10105":"NURSING_HOSPITAL"}.get(code,"HOSPITAL_OTHER")
        return "HEALTH",c,MEDICAL_LABEL.get(c,label)
    if code.startswith("Q102"):
        c={"Q10210":"DENTAL_CLINIC","Q10211":"ORIENTAL_CLINIC"}.get(code,"CLINIC")
        return "HEALTH",c,MEDICAL_LABEL[c]
    return MAJOR.get(major,"UNCLASSIFIED"),"STORE_"+code,label

def load_mapping(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    out={}
    for r in rows:
        code=r["source_minor_code"]
        require(code and code not in out,"Duplicate or empty classification code")
        require(all(r[k] for k in ("source_major_name","source_minor_name","category_group","category_code","category_label")),
                "Invalid classification mapping")
        out[code]=r
    return out

def classify(source,r,mapping):
    if source=="stores":
        code=r["industry_minor_code"]; m=mapping.get(code)
        if m is None or (m["source_major_name"],m["source_middle_name"],m["source_minor_name"])!=(r["industry_major_name"],r["industry_middle_name"],r["industry_minor_name"]):
            return "UNCLASSIFIED","UNMAPPED_STORE",r["industry_minor_name"],"REVIEW"
        return m["category_group"],m["category_code"],m["category_label"],"MAPPED_PROPOSAL"
    if source=="hospitals":
        c=MEDICAL.get(r["facility_type"])
        return "HEALTH",c or "UNMAPPED_MEDICAL",r["facility_type"],"MAPPED_PROPOSAL" if c else "REVIEW"
    if source=="pharmacies":
        return "HEALTH","PHARMACY","약국","MAPPED_PROPOSAL"
    return "CULTURE",CULTURE[source],r["facility_type"],"MAPPED_PROPOSAL"
