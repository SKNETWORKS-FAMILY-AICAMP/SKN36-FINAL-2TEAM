from copy import deepcopy

import pytest

from data.pipelines import safety_snapshot_adapters as s


def sample():
    ids = [f'11{i:08d}' for i in range(427)]
    return {'admin_dong_id': ids, **{name: [1] * 427 for name in s.COUNT_COLS}}, set(ids)


def test_nullable_counts_preserved_without_imputation():
    cols, ids = sample()
    for name in s.COUNT_COLS:
        cols[name][:3] = [None, 0, 5]
    original = deepcopy(cols)
    assert s.validate_table('safety_aggregate_features', cols, ids) == 427
    assert cols == original


@pytest.mark.parametrize('name', s.COUNT_COLS)
@pytest.mark.parametrize('value', [-1, 1.5, True, '1', float('nan'), float('inf')])
def test_invalid_counts_still_block(name, value):
    cols, ids = sample()
    cols[name][0] = value
    with pytest.raises(ValueError, match=f'SAFETY_AGGREGATE_COUNT_INVALID:{name}:invalid_rows=1'):
        s.validate_table('safety_aggregate_features', cols, ids)


def test_missing_count_column_still_blocks():
    cols, ids = sample()
    del cols[s.COUNT_COLS[0]]
    with pytest.raises(ValueError, match='SAFETY_AGGREGATE_SCHEMA_MISMATCH'):
        s.validate_table('safety_aggregate_features', cols, ids)
