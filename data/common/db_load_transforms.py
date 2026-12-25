"""Validated PostGIS and pgvector input transformations."""

import json
import math
import re
import struct

from decimal import Decimal

import shapely
from shapely.errors import GEOSException

from data.common.db_load_mapping import iter_mapped_rows


def geometry_to_ewkb(value, *, srid, geometry_type):

    if type(srid) is not int or srid != 4326:
        raise ValueError("UNSUPPORTED_SRID")

    allowed_types = {
        "Point",
        "MultiPoint",
        "Polygon",
        "MultiPolygon",
        "LineString",
        "MultiLineString",
    }

    if geometry_type not in allowed_types:
        raise ValueError("UNSUPPORTED_GEOMETRY_TYPE")

    try:
        if isinstance(value, (bytes, bytearray, memoryview)):
            geom = shapely.from_wkb(bytes(value))

        elif isinstance(value, str):

            value = value.strip()

            if value.upper().startswith("SRID="):

                match = re.fullmatch(
                    r"SRID=(\d+);(.+)",
                    value,
                    flags=re.IGNORECASE | re.DOTALL,
                )

                if not match:
                    raise ValueError("INVALID_EWKT")

                if int(match.group(1)) != srid:
                    raise ValueError("SRID_MISMATCH")

                geom = shapely.from_wkt(match.group(2))

            elif re.fullmatch(r"[0-9a-fA-F]+", value):

                geom = shapely.from_wkb(
                    bytes.fromhex(value)
                )

            else:
                geom = shapely.from_wkt(value)

        else:
            raise ValueError("INVALID_GEOMETRY_INPUT")

    except GEOSException as exc:
        raise ValueError("GEOMETRY_PARSE_FAILED") from exc

    if geom is None or geom.is_empty:
        raise ValueError("EMPTY_GEOMETRY")

    if shapely.get_srid(geom) not in (0, srid):
        raise ValueError("SRID_MISMATCH")

    if geom.geom_type != geometry_type:
        raise ValueError("GEOMETRY_TYPE_MISMATCH")

    if shapely.get_coordinate_dimension(geom) != 2:
        raise ValueError("INVALID_COORDINATE_DIMENSION")

    for x, y in shapely.get_coordinates(geom):

        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError("NON_FINITE_COORDINATE")

        if not (-180 <= x <= 180 and -90 <= y <= 90):
            raise ValueError("COORDINATE_OUT_OF_RANGE")

    if not geom.is_valid:
        raise ValueError("INVALID_GEOMETRY")

    geom = shapely.set_srid(geom, srid)

    return shapely.to_wkb(
        geom,
        hex=True,
        include_srid=True,
        output_dimension=2,
    )


def vector_to_pgvector(value, *, dimensions):

    if type(dimensions) is not int or not 1 <= dimensions <= 16000:
        raise ValueError("INVALID_VECTOR_DIMENSIONS")

    if not isinstance(value, (list, tuple)):
        raise ValueError("INVALID_VECTOR_INPUT")

    if len(value) != dimensions:
        raise ValueError("VECTOR_DIMENSION_MISMATCH")

    result = []

    for item in value:

        if isinstance(item, bool) or not isinstance(
            item, (int, float, Decimal)
        ):
            raise ValueError("INVALID_VECTOR_ELEMENT")

        try:
            number = float(item)

            if not math.isfinite(number):
                raise ValueError("NON_FINITE_VECTOR")

            # pgvector stores single-precision floating-point values.
            number = struct.unpack(
                "!f", struct.pack("!f", number)
            )[0]

        except OverflowError as exc:
            raise ValueError("VECTOR_FLOAT32_OVERFLOW") from exc

        if not math.isfinite(number):
            raise ValueError("NON_FINITE_VECTOR")

        result.append(number)

    return json.dumps(
        result,
        separators=(",", ":"),
        allow_nan=False,
    )


def iter_transformed_rows(path, spec, *, converters):

    columns = spec.target_columns

    if not set(converters).issubset(columns):
        raise ValueError("UNKNOWN_TRANSFORM_COLUMN")

    if not all(callable(fn) for fn in converters.values()):
        raise ValueError("INVALID_TRANSFORM_FUNCTION")

    transforms = tuple(
        converters.get(col)
        for col in columns
    )

    for row in iter_mapped_rows(path, spec):

        yield tuple(
            fn(value) if fn is not None else value
            for fn, value in zip(
                transforms, row, strict=True
            )
        )
