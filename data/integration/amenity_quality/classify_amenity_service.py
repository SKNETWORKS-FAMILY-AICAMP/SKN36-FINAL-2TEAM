"""#98 STEP 3: service taxonomy from user CSV (110 store types)."""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import pandas as pd

CSV_SHA256 = '4525e5721c984e64ccbe7edb1cc0c8bd91d1ef95b1f2484fe66998904e03ff02'
STORE_RULES = [
    ('R1', 'R102', '독서실/스터디 카페', '공부', 'R10202'),
    ('G2', 'G220', '애완동물/애완용품 소매업', '동물병원', 'G22001'),
    ('M1', 'M111', '동물병원', '동물병원', 'M11101'),
    ('G2', 'G204', '슈퍼마켓', '마트, 식료품점', 'G20404'),
    ('G2', 'G205', '곡물/곡분 소매업', '마트, 식료품점', 'G20501'),
    ('G2', 'G205', '가축 사료 소매업', '마트, 식료품점', 'G20502'),
    ('G2', 'G205', '정육점', '마트, 식료품점', 'G20503'),
    ('G2', 'G205', '건어물/젓갈 소매업', '마트, 식료품점', 'G20504'),
    ('G2', 'G205', '수산물 소매업', '마트, 식료품점', 'G20505'),
    ('G2', 'G205', '채소/과일 소매업', '마트, 식료품점', 'G20506'),
    ('G2', 'G205', '아이스크림 할인점', '마트, 식료품점', 'G20507'),
    ('G2', 'G205', '건강보조식품 소매업', '마트, 식료품점', 'G20508'),
    ('G2', 'G205', '반찬/식료품 소매업', '마트, 식료품점', 'G20509'),
    ('Q1', 'Q101', '종합병원', '병원', 'Q10101'),
    ('Q1', 'Q101', '일반병원', '병원', 'Q10102'),
    ('Q1', 'Q101', '치과병원', '병원', 'Q10103'),
    ('Q1', 'Q101', '한방병원', '병원', 'Q10104'),
    ('Q1', 'Q101', '요양병원', '병원', 'Q10105'),
    ('Q1', 'Q102', '내과/소아과 의원', '병원', 'Q10201'),
    ('Q1', 'Q102', '외과 의원', '병원', 'Q10202'),
    ('Q1', 'Q102', '신경/정신과 의원', '병원', 'Q10203'),
    ('Q1', 'Q102', '피부/비뇨기과 의원', '병원', 'Q10204'),
    ('Q1', 'Q102', '안과 의원', '병원', 'Q10205'),
    ('Q1', 'Q102', '이비인후과 의원', '병원', 'Q10206'),
    ('Q1', 'Q102', '산부인과 의원', '병원', 'Q10207'),
    ('Q1', 'Q102', '성형외과 의원', '병원', 'Q10208'),
    ('Q1', 'Q102', '기타 의원', '병원', 'Q10209'),
    ('Q1', 'Q102', '치과의원', '병원', 'Q10210'),
    ('Q1', 'Q102', '한의원', '병원', 'Q10211'),
    ('Q1', 'Q102', '방사선 진단/병리 검사 의원', '병원', 'Q10212'),
    ('G2', 'G213', '서점', '서점', 'G21301'),
    ('S2', 'S209', '세탁소', '세탁', 'S20901'),
    ('S2', 'S209', '셀프 빨래방', '세탁', 'S20902'),
    ('G2', 'G209', '남성 의류 소매업', '쇼핑', 'G20901'),
    ('G2', 'G209', '여성 의류 소매업', '쇼핑', 'G20902'),
    ('G2', 'G209', '유아용 의류 소매업', '쇼핑', 'G20903'),
    ('G2', 'G209', '한복 소매업', '쇼핑', 'G20904'),
    ('G2', 'G209', '기타 의류 소매업', '쇼핑', 'G20905'),
    ('G2', 'G209', '침구류/커튼 소매업', '쇼핑', 'G20906'),
    ('G2', 'G209', '액세서리/잡화 소매업', '쇼핑', 'G20907'),
    ('G2', 'G209', '가발 소매업', '쇼핑', 'G20908'),
    ('G2', 'G209', '실/섬유제품 소매업', '쇼핑', 'G20909'),
    ('G2', 'G209', '신발 소매업', '쇼핑', 'G20910'),
    ('G2', 'G209', '가방 소매업', '쇼핑', 'G20911'),
    ('G2', 'G215', '약국', '약국', 'G21501'),
    ('R1', 'R104', 'PC방', '오락', 'R10406'),
    ('R1', 'R104', '노래방', '오락', 'R10407'),
    ('P1', 'P106', '요가/필라테스 학원', '운동', 'P10603'),
    ('R1', 'R103', '종합 스포츠시설', '운동', 'R10306'),
    ('R1', 'R103', '헬스장', '운동', 'R10307'),
    ('R1', 'R103', '수영장', '운동', 'R10308'),
    ('R1', 'R103', '볼링장', '운동', 'R10309'),
    ('R1', 'R103', '당구장', '운동', 'R10310'),
    ('R1', 'R103', '골프 연습장', '운동', 'R10311'),
    ('R1', 'R103', '테니스장', '운동', 'R10312'),
    ('R1', 'R103', '탁구장', '운동', 'R10313'),
    ('R1', 'R103', '기타 스포츠시설 운영업', '운동', 'R10314'),
    ('R1', 'R103', '스쿼시/라켓볼장', '운동', 'R10316'),
    ('I2', 'I201', '백반/한정식', '음식점', 'I20101'),
    ('I2', 'I201', '국/탕/찌개류', '음식점', 'I20102'),
    ('I2', 'I201', '족발/보쌈', '음식점', 'I20103'),
    ('I2', 'I201', '전/부침개', '음식점', 'I20104'),
    ('I2', 'I201', '국수/칼국수', '음식점', 'I20105'),
    ('I2', 'I201', '냉면/밀면', '음식점', 'I20106'),
    ('I2', 'I201', '돼지고기 구이/찜', '음식점', 'I20107'),
    ('I2', 'I201', '소고기 구이/찜', '음식점', 'I20108'),
    ('I2', 'I201', '곱창 전골/구이', '음식점', 'I20109'),
    ('I2', 'I201', '닭/오리고기 구이/찜', '음식점', 'I20110'),
    ('I2', 'I201', '횟집', '음식점', 'I20111'),
    ('I2', 'I201', '해산물 구이/찜', '음식점', 'I20112'),
    ('I2', 'I201', '복 요리 전문', '음식점', 'I20113'),
    ('I2', 'I201', '기타 한식 음식점', '음식점', 'I20199'),
    ('I2', 'I202', '중국집', '음식점', 'I20201'),
    ('I2', 'I202', '마라탕/훠궈', '음식점', 'I20202'),
    ('I2', 'I203', '일식 회/초밥', '음식점', 'I20301'),
    ('I2', 'I203', '일식 카레/돈가스/덮밥', '음식점', 'I20302'),
    ('I2', 'I203', '일식 면 요리', '음식점', 'I20303'),
    ('I2', 'I203', '기타 일식 음식점', '음식점', 'I20399'),
    ('I2', 'I204', '경양식', '음식점', 'I20401'),
    ('I2', 'I204', '파스타/스테이크', '음식점', 'I20402'),
    ('I2', 'I204', '패밀리레스토랑', '음식점', 'I20403'),
    ('I2', 'I204', '기타 서양식 음식점', '음식점', 'I20499'),
    ('I2', 'I205', '베트남식 전문', '음식점', 'I20501'),
    ('I2', 'I205', '기타 동남아식 전문', '음식점', 'I20599'),
    ('I2', 'I206', '분류 안된 외국식 음식점', '음식점', 'I20601'),
    ('I2', 'I207', '구내식당', '음식점', 'I20701'),
    ('I2', 'I207', '뷔페', '음식점', 'I20702'),
    ('I2', 'I210', '빵/도넛', '음식점', 'I21001'),
    ('I2', 'I210', '떡/한과', '음식점', 'I21002'),
    ('I2', 'I210', '피자', '음식점', 'I21003'),
    ('I2', 'I210', '버거', '음식점', 'I21004'),
    ('I2', 'I210', '토스트/샌드위치/샐러드', '음식점', 'I21005'),
    ('I2', 'I210', '치킨', '음식점', 'I21006'),
    ('I2', 'I210', '김밥/만두/분식', '음식점', 'I21007'),
    ('I2', 'I210', '아이스크림/빙수', '음식점', 'I21008'),
    ('I2', 'I210', '그 외 기타 간이 음식점', '음식점', 'I21099'),
    ('I2', 'I211', '일반 유흥 주점', '음식점', 'I21101'),
    ('I2', 'I211', '무도 유흥 주점', '음식점', 'I21102'),
    ('I2', 'I211', '생맥주 전문', '음식점', 'I21103'),
    ('I2', 'I211', '요리 주점', '음식점', 'I21104'),
    ('G2', 'G214', '주유소', '주유소', 'G21401'),
    ('G2', 'G214', '가스 충전소', '주유소', 'G21402'),
    ('G2', 'G214', '가정용 연료 소매업', '주유소', 'G21403'),
    ('G2', 'G204', '편의점', '편의점', 'G20405'),
    ('P1', 'P106', '외국어학원', '학원', 'P10615'),
    ('P1', 'P106', '전문자격/고시학원', '학원', 'P10617'),
    ('P1', 'P106', '운전학원', '학원', 'P10623'),
    ('P1', 'P106', '기타 기술/직업 훈련학원', '학원', 'P10625'),
    ('P1', 'P106', '컴퓨터 학원', '학원', 'P10627'),
    ('I2', 'I212', '카페', '카페', 'I21201'),
]

KEY = "handled_record_id"
TYPES = {
    "공부":"STUDY", "동물병원":"VET", "반려동물용품":"PET_SUPPLIES",
    "마트, 식료품점":"GROCERY", "병원":"HOSPITAL", "서점":"BOOKSTORE",
    "세탁":"LAUNDRY", "쇼핑":"SHOPPING", "약국":"PHARMACY",
    "오락":"ENTERTAINMENT", "운동":"FITNESS", "음식점":"RESTAURANT",
    "주유소":"FUEL", "편의점":"CONVENIENCE", "학원":"ACADEMY",
    "카페":"CAFE", "문화":"CULTURE",
}
EXCLUDED = {
    "가축 사료 소매업":"ANIMAL_FEED_NOT_GROCERY",
    "가정용 연료 소매업":"HOUSEHOLD_FUEL_NOT_VEHICLE",
    "일반 유흥 주점":"ADULT_ENTERTAINMENT_OUTSIDE_RESTAURANT",
    "무도 유흥 주점":"ADULT_ENTERTAINMENT_OUTSIDE_RESTAURANT",
    "구내식당":"PUBLIC_ACCESS_UNVERIFIED",
}
OFFICIAL = {
    "hospitals": ("병원", {"CLINIC","DENTAL_CLINIC","DENTAL_HOSPITAL","GENERAL_HOSPITAL",
        "HOSPITAL","MIDWIFERY","NURSING_HOSPITAL","ORIENTAL_CLINIC","ORIENTAL_HOSPITAL",
        "PSYCHIATRIC_HOSPITAL","PUBLIC_HEALTH_BRANCH","PUBLIC_HEALTH_CENTER","TERTIARY_HOSPITAL"}),
    "pharmacies": ("약국", {"PHARMACY"}),
    "culture_artgallery": ("문화", {"ART_GALLERY"}),
    "culture_hall": ("문화", {"CULTURE_HALL"}),
    "culture_library": ("공부", {"LIBRARY"}),
    "culture_museum": ("문화", {"MUSEUM"}),
    "culture_performingplace": ("문화", {"PERFORMANCE_VENUE"}),
}
STORE_KEYS = ["source_major_code","source_middle_code","source_type_name","source_type_code"]
SOURCE_COLS = ["source_dataset_id","category_code",*STORE_KEYS]


def need(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def classify(master):
    need(master[KEY].notna().all() and master[KEY].is_unique, "Invalid facility keys")
    rules = pd.DataFrame(STORE_RULES,columns=[*STORE_KEYS[:3],"original_csv_category",STORE_KEYS[3]])
    need(len(rules)==110 and not rules.duplicated(STORE_KEYS).any(),"Invalid embedded mapping")
    rules["service_category_name"] = rules.original_csv_category
    rules.loc[rules.source_type_name.eq("애완동물/애완용품 소매업"),"service_category_name"]="반려동물용품"
    rules["classification_reason"] = rules.source_type_name.map(EXCLUDED).fillna("CSV_TYPE_SELECTED")
    rules.loc[rules.source_type_name.eq("애완동물/애완용품 소매업"),"classification_reason"]="PET_SUPPLIES_RECLASSIFIED"
    rules.loc[rules.source_type_name.isin(EXCLUDED),"service_category_name"]=None
    rules["service_category_code"]=rules.service_category_name.map(TYPES)
    observed_types=master.loc[master.source_dataset_id.eq("stores"),STORE_KEYS].drop_duplicates()
    check=rules.merge(observed_types,on=STORE_KEYS,how="left",indicator=True,validate="one_to_one")
    need(check._merge.eq("both").all(),"Some of the 110 approved source types are absent/changed")
    base=master[[KEY,*SOURCE_COLS]].copy()
    stores=base.loc[base.source_dataset_id.eq("stores")].merge(rules,on=STORE_KEYS,how="left",validate="many_to_one")
    stores["classification_reason"]=stores.classification_reason.fillna("NOT_IN_USER_CSV")
    # Detect drift rather than silently treating a changed source type code as outside scope.
    triple_set=set(rules[STORE_KEYS[:3]].itertuples(index=False,name=None))
    unmatched=stores.loc[stores.classification_reason.eq("NOT_IN_USER_CSV"),STORE_KEYS[:3]].drop_duplicates()
    need(not triple_set.intersection(unmatched.itertuples(index=False,name=None)), "Store source type code drift")
    others=base.loc[~base.source_dataset_id.eq("stores")].copy()
    others["original_csv_category"]=None
    others["service_category_name"]=None
    others["classification_reason"]="UNRECOGNIZED_SOURCE_OR_CATEGORY"
    for source,(label,allowed) in OFFICIAL.items():
        mask=others.source_dataset_id.eq(source)&others.category_code.isin(allowed)
        others.loc[mask,"service_category_name"]=label
        others.loc[mask,"classification_reason"]="OFFICIAL_MEDICAL_SOURCE" if source in ("hospitals","pharmacies") else "CULTURE_SOURCE_ADDED"
    others["service_category_code"]=others.service_category_name.map(TYPES)
    need(not others.classification_reason.eq("UNRECOGNIZED_SOURCE_OR_CATEGORY").any(),
         "Unrecognized non-store source/category; review before publishing")
    cols=[KEY,"original_csv_category","service_category_name","service_category_code","classification_reason"]
    result=pd.concat([stores[cols],others[cols]],ignore_index=True)
    need(len(result)==len(master) and result[KEY].is_unique,"Mapping coverage mismatch")
    return result,rules


def attach(service,classes):
    need(service[KEY].is_unique and set(service[KEY])==set(classes[KEY]),"Master/service keys differ")
    need(not service.included_in_primary_count.isna().any(),"Null prior count eligibility")
    # Map by key; do not mutate or recalculate any prior duplicate/administrative decisions.
    result=service.join(classes.set_index(KEY),on=KEY,validate="one_to_one")
    result["service_type_selected"]=result.service_category_code.notna()
    result["included_in_service_count"]=result.included_in_primary_count & result.service_type_selected
    result["service_count_unresolved_duplicate"]=result.included_in_service_count & result.step2c_unresolved_duplicate
    result["service_count_disposition"]="OUTSIDE_SERVICE_TAXONOMY"
    result.loc[result.service_type_selected,"service_count_disposition"]="PREVIOUS_PRIMARY_COUNT_EXCLUDED"
    result.loc[result.included_in_service_count,"service_count_disposition"]="SERVICE_COUNT_INCLUDED"
    need(not (result.included_in_service_count & ~result.included_in_primary_count).any(),"Count eligibility expanded")
    need(result.loc[result.included_in_service_count,"admin_dong_id"].notna().all(),"Admin dong missing")
    need(result.loc[result.included_in_service_count,"canonical_facility_id_step2c"].is_unique,"Duplicate canonical IDs in service counts")
    pd.testing.assert_frame_equal(result[service.columns],service)
    return result


def run(amenity_run,previous,out):
    need(not out.exists(),"Output exists; choose a new folder")
    paths={"master":amenity_run/"amenity_facility_master.parquet",
           "previous_service":previous/"amenity_service_count_master_step2c.parquet",
           "previous_report":previous/"amenity_step2c_validation_report.json"}
    hashes={k:sha(p) for k,p in paths.items()}
    prev=json.loads(paths["previous_report"].read_text(encoding="utf-8-sig"))
    need(prev["status"]=="AMENITY_STEP2C_SOURCE_POLICY_VALIDATED","Unexpected prior step")
    need(hashes["master"]==prev["input_sha256"]["master"],"Master hash mismatch")
    need(hashes["previous_service"]==prev["output_sha256"][paths["previous_service"].name],"Prior service hash mismatch")
    master=pd.read_parquet(paths["master"],columns=[KEY,*SOURCE_COLS])
    service=pd.read_parquet(paths["previous_service"])
    need(len(master)==len(service)==prev["original_records"],"Record count mismatch")
    need(int(service.included_in_primary_count.sum())==prev["primary_provisional_count"],"Primary count mismatch")
    classes,rules=classify(master)
    result=attach(service,classes)
    # Use raw type for audit, even if prior master did not retain raw source columns.
    audit=result[[KEY,"service_category_code","service_category_name","classification_reason","included_in_primary_count","included_in_service_count","service_count_unresolved_duplicate"]].merge(master,on=KEY,validate="one_to_one")
    type_audit=audit.groupby([*SOURCE_COLS,"service_category_code","service_category_name","classification_reason"],dropna=False).agg(
       original_records=(KEY,"size"),prior_primary_count=("included_in_primary_count","sum"),
       included_service_count=("included_in_service_count","sum"),unresolved_in_service_count=("service_count_unresolved_duplicate","sum")).reset_index()
    summary=result.loc[result.service_type_selected].groupby(["service_category_code","service_category_name","source_dataset_id"],dropna=False).agg(
       classified_records=(KEY,"size"),prior_primary_count=("included_in_primary_count","sum"),
       included_service_count=("included_in_service_count","sum"),unresolved_in_service_count=("service_count_unresolved_duplicate","sum")).reset_index()
    n=int(result.included_in_service_count.sum());excluded=int((result.included_in_primary_count&~result.service_type_selected).sum())
    need(n+excluded==int(service.included_in_primary_count.sum()),"Count reconciliation failed")
    need(n==int(summary.included_service_count.sum())==int(type_audit.included_service_count.sum()),"Aggregate mismatch")
    need(not result.loc[result.secondary_health_primary_hold,"included_in_service_count"].any(),"Secondary health hold reintroduced")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".amenity_step3_") as tmp:
        folder=Path(tmp)
        result.to_parquet(folder/"amenity_service_classified_master.parquet",index=False)
        rules.to_csv(folder/"amenity_service_type_mapping.csv",index=False,encoding="utf-8-sig")
        type_audit.to_csv(folder/"amenity_service_type_audit.csv",index=False,encoding="utf-8-sig")
        summary.to_csv(folder/"amenity_service_category_summary.csv",index=False,encoding="utf-8-sig")
        need(all(sha(p)==hashes[k] for k,p in paths.items()),"Inputs changed")
        report=dict(status="AMENITY_STEP3_CLASSIFICATION_VALIDATED",service_approval="PENDING_FINAL_FEATURE_VALIDATION",
             original_records=len(result),original_csv_type_count=110,original_csv_sha256=CSV_SHA256,
             selected_store_types=int(rules.service_category_code.notna().sum()),excluded_store_types=len(EXCLUDED),
             category_count=len(TYPES),expected_categories=TYPES,
             prior_primary_count=int(service.included_in_primary_count.sum()),service_count=n,
             primary_outside_service_taxonomy=excluded,unresolved_in_service_count=int(result.service_count_unresolved_duplicate.sum()),
             primary_count_excluded_by_reason=result.loc[result.included_in_primary_count&~result.service_type_selected,"classification_reason"].value_counts().to_dict(),
             count_policy_changes=0,physical_deletions=0,physical_merges=0,input_sha256=hashes,
             output_sha256={p.name:sha(p) for p in folder.iterdir()},
             notes=["Ambiguous duplicate records retain previous count eligibility; no extra deduplication.",
                    "Hospital category includes official medical institutions, including public health centers and midwifery.",
                    "Grocery excludes animal feed; fuel excludes household fuels; two adult nightlife types and canteens outside taxonomy; other restaurants including ordinary pubs retained.",
                    "Unselected types preserved in classified master; absence is not zero coverage; no dong feature generation yet."])
        (folder/"amenity_step3_validation_report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        folder.rename(out)
    return report


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("amenity-run","previous","out"):
        p.add_argument("--"+name,type=Path,required=True)
    print(json.dumps(run(**vars(p.parse_args())),ensure_ascii=False,indent=2))
