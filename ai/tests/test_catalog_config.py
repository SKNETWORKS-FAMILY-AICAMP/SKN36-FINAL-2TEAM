from app.core.config import load_amenity_catalog
from app.core.enums import AmenityGroup


def test_load_catalog():
    catalog = load_amenity_catalog()

    assert set(catalog.active_group_codes) == set(AmenityGroup)
    assert len(catalog.active_group_codes) == 7
    assert len(catalog.facility_to_group) == 15
    assert len(catalog.active_facility_codes) == 14


def test_shopping_is_inactive():
    catalog = load_amenity_catalog()

    assert catalog.facility_to_group["SHOPPING"] == AmenityGroup.LEISURE
    assert "SHOPPING" not in catalog.active_facility_codes


def test_active_facility_mapping():
    catalog = load_amenity_catalog()

    active_codes = catalog.active_facility_codes

    assert len(active_codes) == len(set(active_codes))

    assert set(active_codes).issubset(
        catalog.facility_to_group.keys()
    )

    active_groups = {
        catalog.facility_to_group[code]
        for code in active_codes
    }

    assert active_groups == set(AmenityGroup)