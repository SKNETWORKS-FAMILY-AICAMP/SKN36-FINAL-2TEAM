"""Source-scoped facility records; no assertion of physical facility identity."""
import pyarrow as pa

DATASET = "amenity_reference"
VERSION = "1.0.0"
INPUTS = ("stores", "hospitals", "pharmacies", "culture_artgallery", "culture_hall",
          "culture_library", "culture_museum", "culture_performingplace")
CULTURE = dict(zip(INPUTS[3:], ("ART_GALLERY", "CULTURE_HALL", "LIBRARY", "MUSEUM", "PERFORMANCE_VENUE")))
COMMON = """record_id facility_id source_dataset_id source_version quality_status facility_name address
lat lon coordinate_status source_crs region_status reference_period admin_dong_id""".split()
EXTRA = {
    "stores": """industry_major_code industry_major_name industry_middle_code industry_middle_name
industry_minor_code industry_minor_name branch_name floor_raw road_address parcel_address
admin_dong_code_raw sigungu_name ksic_code""".split(),
    "hospitals": ["facility_type", "facility_type_code", "sigungu_name", "opened_date"],
    "pharmacies": ["facility_type", "facility_type_code", "sigungu_name", "opened_date"],
    **{n: ["facility_type"] for n in CULTURE},
}
S, F, I, B = pa.string(), pa.float64(), pa.int64(), pa.bool_()
def schema(strings, **other):
    return pa.schema([pa.field(n,S) for n in strings.split()] + [pa.field(n,t) for n,t in other.items()])
MASTER = schema("""handled_record_id source_dataset_id source_record_id source_facility_id source_version
facility_name branch_name address road_address parcel_address floor_raw source_district
source_admin_dong_code_raw admin_dong_id source_reference_period source_quality_status source_crs
source_region_status scope_status coordinate_status category_group category_code category_label
source_type_code source_type_name source_major_code source_major_name source_middle_code source_middle_name
ksic_code classification_status count_policy duplicate_status""", lat=F, lon=F, candidate_count=I)
CANDIDATE = schema("""handled_record_id left_facility_key right_facility_key left_source right_source
match_status preferred_source reason""", distance_m=F, exact_address=B, branch_conflict=B, floor_conflict=B)
LINEAGE = schema("lineage_id handled_record_id output_file input_file input_record_id relation_type")
