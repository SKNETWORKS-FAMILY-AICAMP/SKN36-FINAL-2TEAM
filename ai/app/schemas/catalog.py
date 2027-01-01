from typing import Self

from pydantic import Field, model_validator

from app.core.enums import AmenityGroup
from app.schemas.common import BaseSchema


class AmenityGroupCatalog(BaseSchema):
    catalog_version: str

    active_group_codes: list[AmenityGroup] = Field(
        min_length=7,
        max_length=7,
    )

    facility_to_group: dict[str, AmenityGroup]

    active_facility_codes: list[str]

    @model_validator(mode="after")
    def validate_catalog(self) -> Self:
        """활성 그룹과 시설 매핑의 정합성을 검증한다."""
        active_groups = set(self.active_group_codes)
        if (
            len(active_groups) != len(self.active_group_codes)
            or active_groups != set(AmenityGroup)
        ):
            raise ValueError("All seven amenity groups must appear exactly once")

        active_facilities = set(self.active_facility_codes)
        if len(active_facilities) != len(self.active_facility_codes):
            raise ValueError("Active facility codes must be unique")

        if any(not code.strip() for code in self.facility_to_group):
            raise ValueError("Facility codes must not be blank")

        if not active_facilities.issubset(self.facility_to_group):
            raise ValueError("Every active facility must have a group mapping")

        covered_groups = {
            self.facility_to_group[code] for code in active_facilities
        }
        if covered_groups != active_groups:
            raise ValueError("Every active group must have an active facility")

        return self
