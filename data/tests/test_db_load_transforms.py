import json

import pytest
import shapely

from data.common.db_load_transforms import (
    geometry_to_ewkb,
    vector_to_pgvector,
)


def test_wkt():
    result = geometry_to_ewkb(
        "POINT(126.978 37.5665)",
        srid=4326,
        geometry_type="Point",
    )

    geom = shapely.from_wkb(bytes.fromhex(result))

    assert shapely.get_srid(geom) == 4326
    assert geom.x == pytest.approx(126.978)
    assert geom.y == pytest.approx(37.5665)


def test_wkb():
    value = shapely.to_wkb(
        shapely.Point(127, 37)
    )

    result = geometry_to_ewkb(
        value,
        srid=4326,
        geometry_type="Point",
    )

    geom = shapely.from_wkb(bytes.fromhex(result))

    assert geom.geom_type == "Point"
    assert shapely.get_srid(geom) == 4326


def test_multipolygon():

    result = geometry_to_ewkb(
        "MULTIPOLYGON(((126 37,127 37,127 38,126 37)))",
        srid=4326,
        geometry_type="MultiPolygon",
    )

    geom = shapely.from_wkb(bytes.fromhex(result))

    assert geom.is_valid
    assert geom.geom_type == "MultiPolygon"


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ("POINT EMPTY", "EMPTY_GEOMETRY"),
        ("POINT(200 37)", "COORDINATE_OUT_OF_RANGE"),
        ("POINT(127 100)", "COORDINATE_OUT_OF_RANGE"),
        ("POINT Z (127 37 10)", "INVALID_COORDINATE_DIMENSION"),
        ("SRID=3857;POINT(127 37)", "SRID_MISMATCH"),
        ("LINESTRING(126 37,127 38)", "GEOMETRY_TYPE_MISMATCH"),
        ("INVALID WKT", "GEOMETRY_PARSE_FAILED"),
        (None, "INVALID_GEOMETRY_INPUT"),
    ],
)
def test_invalid_geometry(value, error):

    with pytest.raises(ValueError, match=error):
        geometry_to_ewkb(
            value,
            srid=4326,
            geometry_type="Point",
        )


def test_invalid_polygon():

    with pytest.raises(ValueError, match="INVALID_GEOMETRY"):
        geometry_to_ewkb(
            "POLYGON((0 0,1 1,0 1,1 0,0 0))",
            srid=4326,
            geometry_type="Polygon",
        )


def test_vector():

    result = vector_to_pgvector(
        [0.1, 0.2, 0.3],
        dimensions=3,
    )

    assert json.loads(result) == pytest.approx(
        [0.1, 0.2, 0.3]
    )


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ([0.1, 0.2], "VECTOR_DIMENSION_MISMATCH"),
        ([0.1, 0.2, float("nan")], "NON_FINITE_VECTOR"),
        ([0.1, 0.2, float("inf")], "NON_FINITE_VECTOR"),
        ([0.1, 0.2, True], "INVALID_VECTOR_ELEMENT"),
        ([0.1, 0.2, "0.3"], "INVALID_VECTOR_ELEMENT"),
        ([0.1, 0.2, 1e100], "VECTOR_FLOAT32_OVERFLOW"),
        (None, "INVALID_VECTOR_INPUT"),
    ],
)
def test_invalid_vector(value, error):

    with pytest.raises(ValueError, match=error):
        vector_to_pgvector(
            value,
            dimensions=3,
        )
