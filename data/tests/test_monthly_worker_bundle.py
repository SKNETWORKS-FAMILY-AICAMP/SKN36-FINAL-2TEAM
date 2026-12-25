from pathlib import Path
import json
import zipfile

import pytest

from infra.glue.monthly_update import build_worker_bundle as builder
from infra.glue.monthly_update import worker_bootstrap as boot


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    for name in boot.FILES:
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('x = 1\n' if p.suffix == '.py' else '{}', encoding='utf-8')
    (root / '.env').write_text('DUMMY_SECRET=not_packaged')
    raw = root / 'data/storage/raw/security_lights.csv'
    raw.parent.mkdir(parents=True)
    raw.write_text('not_packaged')
    return root


def test_deterministic_and_allowlist(repo, tmp_path):
    a, b = tmp_path / 'a.zip', tmp_path / 'b.zip'
    assert builder.build(repo, a) == builder.build(repo, b)
    with zipfile.ZipFile(a) as z:
        assert set(z.namelist()) == boot.FILES | {boot.MANIFEST}


def test_extract_roundtrip(repo, tmp_path):
    a = tmp_path / 'a.zip'
    sha = builder.build(repo, a)
    dest = tmp_path / 'extracted'
    boot.extract(a, sha, dest)
    assert all((dest / n).read_bytes() == (repo / n).read_bytes() for n in boot.FILES)


def test_missing_source_fails_before_output(repo, tmp_path):
    (repo / next(iter(boot.FILES))).unlink()
    a = tmp_path / 'a.zip'
    with pytest.raises(ValueError, match='MISSING_OR_UNSAFE_SOURCE'):
        builder.build(repo, a)
    assert not a.exists()


def test_python311_syntax_gate(repo, tmp_path):
    (repo / next(n for n in boot.FILES if n.endswith('.py'))).write_text('type NewAlias = int\n')
    with pytest.raises(SyntaxError):
        builder.build(repo, tmp_path / 'a.zip')


def test_wrong_digest(repo, tmp_path):
    a = tmp_path / 'a.zip'
    builder.build(repo, a)
    with pytest.raises(ValueError, match='BUNDLE_CHECKSUM_MISMATCH'):
        boot.extract(a, '0' * 64, tmp_path / 'dest')


def test_unexpected_member_rejected(repo, tmp_path):
    a = tmp_path / 'a.zip'
    builder.build(repo, a)
    with zipfile.ZipFile(a, 'a') as z:
        z.writestr('../unsafe.py', 'x=1')
    with pytest.raises(ValueError, match='BUNDLE_FILE_SET_MISMATCH'):
        boot.extract(a, boot.digest(a.read_bytes()), tmp_path / 'dest')


def test_no_overwrite(repo, tmp_path):
    a = tmp_path / 'a.zip'
    a.write_bytes(b'prior')
    with pytest.raises(FileExistsError):
        builder.build(repo, a)
    assert a.read_bytes() == b'prior'


def test_invalid_live_claim_rejected(tmp_path):
    with pytest.raises(ValueError, match='CLAIM_REQUIRED'):
        boot.invoke(tmp_path, check_only=False)


def test_check_only_does_not_start_worker(monkeypatch, tmp_path):
    from types import SimpleNamespace
    seen = {}
    def fake(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(boot.subprocess, 'run', fake)
    monkeypatch.setenv('ESCAPEHOME_DATA_STORAGE', 'old')
    assert boot.invoke(tmp_path, check_only=True) == 0
    assert seen['cmd'][1] == '-c'
    assert seen['env']['AWS_EC2_METADATA_DISABLED'] == 'true'
    assert 'ESCAPEHOME_DATA_STORAGE' not in seen['env']
