from dataclasses import dataclass


DATA_VERSION = "api_design_v3-recommendation-fixtures-v1"
FORMULA_VERSION = "v21-api_design_v3-ranking-v1"

# Jobs queued before the rename still refer to the same dataset and formula.
SUPPORTED_VERSIONS = {
    (DATA_VERSION, FORMULA_VERSION),
    ("prototype-recommendation-fixtures-v1", "v21-prototype-ranking-v1"),
}


@dataclass(frozen=True)
class Trade:
    housing_type: str
    deposit: int
    rent: int
    area_m2: int
    count: int


@dataclass(frozen=True)
class Candidate:
    code: str
    name: str
    longitude: float
    latitude: float
    commute_minutes: int | None
    facility_minutes: int
    trades: tuple[Trade, ...]
    legal_codes: tuple[str, ...] = ()
    expanded_samples: tuple[tuple[Trade, ...], ...] = ()


# Only the identifiers resemble real Seoul codes so API-013 selections work in the demo.
# Prices, counts, coordinates and travel indicators below are synthetic.
def _trades(deposit: int, rent: int, count: int = 32) -> tuple[Trade, ...]:
    return tuple(
        Trade(housing_type, deposit + offset, rent, 25, count)
        for housing_type, offset in (
            ("APARTMENT", 0), ("MULTI_FAMILY", -1_000_000), ("OFFICETEL", 0), ("DETACHED", -1_000_000),
        )
    )


CANDIDATES = (
    Candidate("1162052500", "테스트 관악 A", 126.92, 37.47, 24, 10, _trades(9_000_000, 400_000),
              ("1162010200",)),
    Candidate("1162054500", "테스트 관악 B", 126.94, 37.46, 35, 4, _trades(8_000_000, 450_000)),
    Candidate("1162056500", "테스트 관악 C", 126.96, 37.47, 67, 5, _trades(7_000_000, 350_000)),
    Candidate("1159052000", "테스트 동작 A", 126.94, 37.50, 21, 8, _trades(13_000_000, 550_000)),
    Candidate("1159053000", "테스트 동작 B", 126.96, 37.50, 30, 6, _trades(9_000_000, 450_000, 8),
              expanded_samples=(_trades(9_500_000, 500_000, 22),)),
    Candidate("1111051500", "테스트 종로 A", 126.97, 37.58, None, 5, _trades(9_000_000, 500_000)),
    Candidate("1111053000", "테스트 종로 B", 126.97, 37.57, 36, 6, _trades(10_000_000, 500_000, 5)),
)
