from contextlib import contextmanager
from pathlib import Path
import json

import pytest

from data.common import db_loading as db


def spec():
    return dict(dataset='fixture', feature_id='feature', file='data.jsonl',
                target_schema='sandbox', target_table='example', key_columns=['id'],
                columns={'id': {'kind': 'scalar', 'source': 'id'},
                         'point': {'kind': 'point_4326', 'lon': 'lon', 'lat': 'lat'},
                         'embedding': {'kind': 'vector', 'source': 'embedding', 'dimensions': 3},
                         'extra': {'kind': 'jsonb', 'source': 'extra'}})


def record(i=1):
    return dict(id=i, lon=127.1, lat=37.5, embedding=[1, 2, 3], extra={'msg': "' OR 1=1 --"})


def fixture(root, rows=None):
    p = root / 'storage/processed/policy/fixture/runs/test/data.jsonl'
    p.parent.mkdir(parents=True)
    p.write_text(''.join(json.dumps(r) + '\n' for r in (rows if rows is not None else [record()])), encoding='utf-8')
    sha, size = db.fingerprint(p)
    release = dict(dataset_id='fixture', run_id='test', outputs=[dict(path=p.relative_to(root).as_posix(), sha256=sha, bytes=size)])
    def resolver(dataset, feature, *, root):
        assert dataset == 'fixture' and feature == 'feature'
        return release
    return p, release, resolver


class MockDB:
    def __init__(self, *, fail=False):
        self.events = []
        self.params = []
        self.fail = fail
        self.rowcount = 0
        self.keys = set()

    @contextmanager
    def connector(self, dsn):
        assert dsn == 'mock'
        yield self

    @contextmanager
    def transaction(self):
        self.events.append('BEGIN')
        try:
            yield
        except Exception:
            self.events.append('ROLLBACK')
            raise
        else:
            self.events.append('COMMIT')

    @contextmanager
    def cursor(self):
        yield self

    def execute(self, sql):
        self.events.append(sql)
        if sql.startswith('INSERT INTO "sandbox"'):
            if self.fail:
                raise RuntimeError('database rejected')
            self.rowcount = len(self.keys)

    def executemany(self, sql, params):
        self.events.append(sql)
        for row in params:
            if row[0] in self.keys:
                raise RuntimeError('duplicate source key')
            self.keys.add(row[0])
            self.params.append(row)


def test_plan_no_connection(tmp_path):
    _, _, resolver = fixture(tmp_path)
    def blocked(*args):
        pytest.fail('plan connected to DB')
    result = db.load(db.Mapping.parse(spec()), tmp_path, resolver=resolver, connector=blocked)
    assert result['status'] == 'APPROVED_RELEASE_PLAN_VALIDATED' and result['rows'] == 1 and not result['db_written']


@pytest.mark.parametrize('field,value', [('target_schema', 'pg_catalog'), ('target_table', 'x; drop table y'), ('target_table', 'x"')])
def test_reject_identifiers(field, value):
    cfg = spec(); cfg[field] = value
    with pytest.raises(ValueError):
        db.Mapping.parse(cfg)


@pytest.mark.parametrize('change', [dict(lon=181), dict(lat=None), dict(embedding=[1, 2]), dict(embedding=[1, 2, float('nan')]), dict(id=None), dict(id=''), dict(lon=True)])
def test_invalid_values(change):
    with pytest.raises(ValueError):
        db.row_params(db.Mapping.parse(spec()), record() | change)


def test_bound_params_and_commit(tmp_path):
    _, _, resolver = fixture(tmp_path, [record(1), record(2)])
    conn = MockDB()
    r = db.load(db.Mapping.parse(spec()), tmp_path, batch_size=1, apply=True, dsn='mock', resolver=resolver, connector=conn.connector)
    assert r['db_written'] and r['rows'] == r['affected_rows'] == 2
    assert conn.events[-1] == 'COMMIT'
    sql = '\n'.join(conn.events)
    assert 'ON CONFLICT ("id") DO UPDATE' in sql and 'ADD PRIMARY KEY ("id")' in sql
    assert 'st_makepoint(%s, %s)' in sql and 'vector(3)' in sql and 'pg_catalog.jsonb' in sql
    assert 'OR 1=1' not in sql and 'OR 1=1' in conn.params[0][-1]


def test_failed_db_rolls_back(tmp_path):
    _, _, resolver = fixture(tmp_path)
    conn = MockDB(fail=True)
    with pytest.raises(RuntimeError):
        db.load(db.Mapping.parse(spec()), tmp_path, apply=True, dsn='mock', resolver=resolver, connector=conn.connector)
    assert conn.events[-1] == 'ROLLBACK'


def test_duplicate_across_batches_rolls_back(tmp_path):
    _, _, resolver = fixture(tmp_path, [record(), record()])
    conn = MockDB()
    with pytest.raises(RuntimeError, match='duplicate'):
        db.load(db.Mapping.parse(spec()), tmp_path, apply=True, batch_size=1, dsn='mock', resolver=resolver, connector=conn.connector)
    assert conn.events[-1] == 'ROLLBACK'
    assert not any(s.startswith('INSERT INTO "sandbox"') for s in conn.events)


def test_approval_denied_before_db(tmp_path):
    def resolver(*args, **kwargs):
        raise ValueError('Approval blocked')
    with pytest.raises(ValueError, match='Approval blocked'):
        db.load(db.Mapping.parse(spec()), tmp_path, resolver=resolver)


def test_changed_release_file(tmp_path):
    p, _, resolver = fixture(tmp_path)
    p.write_text('tampered', encoding='utf-8')
    with pytest.raises(ValueError, match='RELEASE_FILE_CHANGED'):
        db.load(db.Mapping.parse(spec()), tmp_path, resolver=resolver)


def test_staging_blocked(tmp_path):
    p, release, resolver = fixture(tmp_path)
    q = tmp_path / 'storage/processed/.staging/fixture/runs/test/data.jsonl'
    q.parent.mkdir(parents=True)
    p.rename(q)
    release['outputs'][0]['path'] = q.relative_to(tmp_path).as_posix()
    with pytest.raises(ValueError, match='NOT_A_PROMOTED_RELEASE_FILE'):
        db.load(db.Mapping.parse(spec()), tmp_path, resolver=resolver)


def test_reapproval_failure_rolls_back(tmp_path):
    _, _, base = fixture(tmp_path)
    conn = MockDB()
    calls = 0
    def resolver(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 3:
            raise ValueError('revoked')
        return base(*args, **kwargs)
    with pytest.raises(ValueError, match='revoked'):
        db.load(db.Mapping.parse(spec()), tmp_path, apply=True, dsn='mock', resolver=resolver, connector=conn.connector)
    assert conn.events[-1] == 'ROLLBACK'


def test_empty_release(tmp_path):
    _, _, resolver = fixture(tmp_path, [])
    with pytest.raises(ValueError, match='INVALID_RELEASE_FINGERPRINT'):
        db.load(db.Mapping.parse(spec()), tmp_path, resolver=resolver)
