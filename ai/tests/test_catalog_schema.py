import pytest
from pydantic import ValidationError

from app.core.enums import AmenityGroup
from app.schemas.catalog import AmenityGroupCatalog


@pytest.fixture
def catalog_data():
    groups = list(AmenityGroup)

    return {
        "catalog_version": "test-1.0",
        "active_group_codes": groups,
        "facility_to_group": {
            f"TEST_{i}": group
            for i, group in enumerate(groups)
        },
        "active_facility_codes": [
            f"TEST_{i}" for i in range(len(groups))
        ],
    }


def test_valid_catalog(catalog_data):
    result = AmenityGroupCatalog(**catalog_data)

    assert len(result.active_group_codes) == 7


def test_invalid_group_count(catalog_data):
    catalog_data["active_group_codes"] = [
        AmenityGroup.HEALTH
    ]

    with pytest.raises(ValidationError):
        AmenityGroupCatalog(**catalog_data)


def test_invalid_group_code(catalog_data):
    catalog_data["facility_to_group"]["TEST_0"] = "invalid"

    with pytest.raises(ValidationError):
        AmenityGroupCatalog(**catalog_data)