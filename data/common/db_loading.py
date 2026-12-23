"""Load only a currently approved local release into a pre-existing PostgreSQL table.

No automatic schema creation, S3 candidate promotion, embedding generation or DELETE.
The caller supplies a reviewed mapping and a least-privilege connection.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

IDENT = re.compile(r"[a-z_][a-z0-9_]{0,62}\Z")
TOKEN = re.compile(r"[A-Za-z0-9_-]+\Z")
FILE = re.compile(r"[A-Za-z0-9_-]+\.(parquet|jsonl)\Z")


def require(condition, code):
    if not condition:
        raise ValueError(code)


def ident(value):
    require(isinstance(value, str) and IDENT.fullmatch(value), "INVALID_SQL_IDENTIFIER")
    return '"' + value + '"'


def fingerprint(path):
    h = hashlib.sha256()
    size = 0
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
            size += len(block)
    return h.hexdigest(), size


@dataclass(frozen=True)
class Column:
    target: str
    kind: str
    sources: tuple[str, ...]
    dimensions: int | None = None


@dataclass(frozen=True)
class Mapping:
    dataset: str
    feature_id: str
    file: str
    schema: str
    table: str
    keys: tuple[str, ...]
    columns: tuple[Column, ...]
    extension_schema: str = 'public'

    @classmethod
    def parse(cls, value):
        require(isinstance(value, dict), 'INVALID_MAPPING')
        mandatory = {'dataset', 'feature_id', 'file', 'target_schema', 'target_table', 'key_columns', 'columns'}
        require(mandatory <= value.keys() <= mandatory | {'extension_schema'}, 'INVALID_MAPPING_FIELDS')
        dataset, feature, file = (value[k] for k in ('dataset', 'feature_id', 'file'))
        require(isinstance(dataset, str) and TOKEN.fullmatch(dataset), 'INVALID_DATASET')
        require(isinstance(feature, str) and feature.strip() and len(feature) <= 256, 'INVALID_FEATURE')
        require(isinstance(file, str) and FILE.fullmatch(file) and file != 'lineage.parquet', 'INVALID_DATA_FILE')
        schema, table, ext = value['target_schema'], value['target_table'], value.get('extension_schema', 'public')
        for name in (schema, table, ext):
            ident(name)
        require(not schema.startswith('pg_') and schema != 'information_schema', 'SYSTEM_SCHEMA_BLOCKED')
        specs, keys = value['columns'], value['key_columns']
        require(isinstance(specs, dict) and 0 < len(specs) <= 200, 'INVALID_COLUMNS')
        require(isinstance(keys, list) and keys and all(isinstance(k, str) and k in specs for k in keys)
                and len(set(keys)) == len(keys), 'INVALID_KEY_COLUMNS')
        columns = []
        for target, spec in specs.items():
            ident(target)
            require(isinstance(spec, dict), 'INVALID_COLUMN_SPEC')
            kind = spec.get('kind')
            require(kind in ('scalar', 'jsonb', 'point_4326', 'vector'), 'INVALID_COLUMN_KIND')
            fields = {'kind', 'lon', 'lat'} if kind == 'point_4326' else {'kind', 'source', 'dimensions'} if kind == 'vector' else {'kind', 'source'}
            require(set(spec) == fields, 'INVALID_COLUMN_SPEC_FIELDS')
            sources = (spec['lon'], spec['lat']) if kind == 'point_4326' else (spec['source'],)
            require(all(isinstance(x, str) and x and len(x) <= 256 for x in sources), 'INVALID_SOURCE_COLUMN')
            dim = spec.get('dimensions')
            if kind == 'vector':
                require(type(dim) is int and 1 <= dim <= 16000, 'INVALID_VECTOR_DIMENSIONS')
            require(target not in keys or kind == 'scalar', 'NON_SCALAR_KEY_BLOCKED')
            columns.append(Column(target, kind, sources, dim))
        return cls(dataset, feature, file, schema, table, tuple(keys), tuple(columns), ext)


def number(value):
    require(type(value) in (int, float, Decimal), 'INVALID_NUMERIC_VALUE')
    try:
        n = float(value)
    except (OverflowError, ValueError):
        raise ValueError('INVALID_NUMERIC_VALUE') from None
    require(math.isfinite(n), 'NON_FINITE_NUMBER')
    return n


def row_params(mapping, row):
    require(isinstance(row, dict), 'INVALID_ROW')
    result = []
    for column in mapping.columns:
        require(all(s in row for s in column.sources), 'SOURCE_COLUMN_MISSING')
        values = tuple(row[s] for s in column.sources)
        value = values[0]
        if column.target in mapping.keys:
            require(value is not None and value != '', 'NULL_OR_EMPTY_KEY')
        if column.kind == 'point_4326':
            if values == (None, None):
                result.extend((None, None))
                continue
            lon, lat = map(number, values)
            require(-180 <= lon <= 180 and -90 <= lat <= 90, 'INVALID_WGS84_COORDINATE')
            result.extend((lon, lat))
        elif column.kind == 'vector':
            if value is None:
                result.append(None)
                continue
            require(isinstance(value, (tuple, list)) and len(value) == column.dimensions, 'VECTOR_DIMENSION_MISMATCH')
            result.append('[' + ','.join(format(number(x), '.17g') for x in value) + ']')
        elif column.kind == 'jsonb':
            result.append(None if value is None else json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')))
        else:
            require(not isinstance(value, (dict, list, tuple, set)), 'NON_SCALAR_VALUE')
            if type(value) in (float, Decimal):
                require(math.isfinite(value), 'NON_FINITE_NUMBER')
            require(not isinstance(value, str) or '\x00' not in value, 'NUL_IN_TEXT')
            result.append(value)
    return tuple(result)


def batches(path, mapping, batch_size):
    require(type(batch_size) is int and 1 <= batch_size <= 10000, 'INVALID_BATCH_SIZE')
    if path.suffix == '.parquet':
        import pyarrow.parquet as pq
        parquet = pq.ParquetFile(path)
        fields = list(dict.fromkeys(s for c in mapping.columns for s in c.sources))
        require(set(fields) <= set(parquet.schema_arrow.names), 'SOURCE_COLUMN_MISSING')
        for batch in parquet.iter_batches(batch_size=batch_size, columns=fields):
            yield [row_params(mapping, row) for row in batch.to_pylist()]
    elif path.suffix == '.jsonl':
        chunk = []
        with path.open(encoding='utf-8-sig') as f:
            for line in f:
                require(bool(line.strip()), 'EMPTY_JSONL_RECORD')
                chunk.append(row_params(mapping, json.loads(line)))
                if len(chunk) == batch_size:
                    yield chunk
                    chunk = []
        if chunk:
            yield chunk
    else:
        raise ValueError('UNSUPPORTED_FILE_TYPE')


def approved_release(mapping, root, resolver=None):
    if resolver is None:
        from data.common.promotion import resolve_current
        resolver = resolve_current
    release = resolver(mapping.dataset, mapping.feature_id, root=root)
    require(release.get('dataset_id') == mapping.dataset and isinstance(release.get('run_id'), str)
            and TOKEN.fullmatch(release['run_id']), 'RELEASE_IDENTITY_MISMATCH')
    matches = [e for e in release['outputs'] if Path(e['path']).name == mapping.file]
    require(len(matches) == 1, 'APPROVED_FILE_NOT_UNIQUE')
    item = matches[0]
    relative = Path(item['path'])
    path = root / relative
    parts = relative.parts
    require(not relative.is_absolute() and '..' not in parts and '\\' not in item['path'] and ':' not in item['path']
            and len(parts) >= 7 and parts[:2] == ('storage', 'processed')
            and not any(p.startswith('.') or p.startswith('_') for p in parts[2:])
            and parts[-4:-1] == (mapping.dataset, 'runs', release['run_id'])
            and path.resolve() == path and path.is_file(), 'NOT_A_PROMOTED_RELEASE_FILE')
    require(isinstance(item.get('sha256'), str) and re.fullmatch('[0-9a-f]{64}', item['sha256'])
            and type(item.get('bytes')) is int and item['bytes'] > 0, 'INVALID_RELEASE_FINGERPRINT')
    require(fingerprint(path) == (item['sha256'], item['bytes']), 'RELEASE_FILE_CHANGED')
    return release, item, path


@contextmanager
def snapshot(mapping, root, resolver=None):
    release, item, path = approved_release(mapping, root, resolver)
    # Private temporary copy prevents a changed source file from being loaded mid-stream.
    with tempfile.TemporaryDirectory(prefix='escapehome-db-load-') as tmp:
        local = Path(tmp) / mapping.file
        shutil.copyfile(path, local)
        require(fingerprint(local) == (item['sha256'], item['bytes']), 'SNAPSHOT_HASH_MISMATCH')
        yield release, item, local


def statements(mapping, temp):
    target = f'{ident(mapping.schema)}.{ident(mapping.table)}'
    name = ident(temp)
    stage = f'pg_temp.{name}'
    columns = ', '.join(ident(c.target) for c in mapping.columns)
    keys = ', '.join(ident(k) for k in mapping.keys)
    ext = ident(mapping.extension_schema)
    values = []
    for c in mapping.columns:
        if c.kind == 'point_4326':
            values.append(f'{ext}.st_setsrid({ext}.st_makepoint(%s, %s), 4326)')
        elif c.kind == 'vector':
            values.append(f'CAST(%s AS {ext}.vector({c.dimensions}))')
        elif c.kind == 'jsonb':
            values.append('CAST(%s AS pg_catalog.jsonb)')
        else:
            values.append('%s')
    update = ', '.join(f'{ident(c.target)} = EXCLUDED.{ident(c.target)}' for c in mapping.columns if c.target not in mapping.keys)
    action = 'DO UPDATE SET ' + update if update else 'DO NOTHING'
    return (
        f'CREATE TEMP TABLE {name} ON COMMIT DROP AS SELECT {columns} FROM {target} WITH NO DATA',
        f'ALTER TABLE {stage} ADD PRIMARY KEY ({keys})',
        f'INSERT INTO {stage} ({columns}) VALUES ({", ".join(values)})',
        f'INSERT INTO {target} ({columns}) SELECT {columns} FROM {stage} WHERE TRUE ON CONFLICT ({keys}) {action}',
    )


def connect(dsn):
    import psycopg
    return psycopg.connect(dsn, autocommit=True)


def load(mapping, root, *, batch_size=1000, dsn=None, apply=False, resolver=None, connector=None):
    root = Path(root).resolve()
    if apply:
        require(isinstance(dsn, str) and bool(dsn.strip()), 'DB_LOAD_DSN_REQUIRED')
    with snapshot(mapping, root, resolver) as (release, item, local):
        result = dict(dataset_id=mapping.dataset, feature_id=mapping.feature_id, run_id=release['run_id'],
                      file=mapping.file, source_sha256=item['sha256'], target=f'{mapping.schema}.{mapping.table}',
                      rows=0, db_written=False)
        if not apply:
            for chunk in batches(local, mapping, batch_size):
                result['rows'] += len(chunk)
            require(result['rows'] > 0, 'EMPTY_RELEASE')
            result['status'] = 'APPROVED_RELEASE_PLAN_VALIDATED'
            return result
        def recheck():
            current, entry, _ = approved_release(mapping, root, resolver)
            require(current == release and entry == item, 'APPROVAL_OR_RELEASE_CHANGED')
        connector = connector or connect
        create, unique, insert, merge = statements(mapping, 'load_' + uuid4().hex)
        with connector(dsn) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(create)
                    cur.execute(unique)
                    for chunk in batches(local, mapping, batch_size):
                        cur.executemany(insert, chunk)
                        result['rows'] += len(chunk)
                    require(result['rows'] > 0, 'EMPTY_RELEASE')
                    recheck()
                    cur.execute(merge)
                    result['affected_rows'] = cur.rowcount
                    recheck()
        result.update(status='COMMITTED', db_written=True)
        return result
