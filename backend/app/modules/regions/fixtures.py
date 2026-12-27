DATA_VERSION = "api_design_v3-region-fixtures-v1"

# Name/code pairs cross-checked against the October 2026 Seoul MOIS extract.
# Only the administrative dongs represented in the recommendation fixtures are included.
DISTRICTS = (
    ("11110", "종로구", (("1111051500", "청운효자동"), ("1111053000", "사직동"))),
    ("11590", "동작구", (("1159052000", "노량진제2동"), ("1159053000", "상도제1동"))),
    ("11620", "관악구", (("1162052500", "보라매동"), ("1162054500", "청림동"), ("1162056500", "성현동"))),
)

# These display addresses and coordinates are synthetic and only used without a search key.
PLACES = (
    ("테스트 관악 목적지", "서울 관악구 테스트 주소 1", 127.03, 37.5),
    ("테스트 동작 목적지", "서울 동작구 테스트 주소 2", 126.94, 37.50),
    ("테스트 종로 목적지", "서울 종로구 테스트 주소 3", 126.97, 37.58),
)
