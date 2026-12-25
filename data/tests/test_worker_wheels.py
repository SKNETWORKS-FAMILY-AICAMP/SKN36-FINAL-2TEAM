import zipfile

import pytest

from infra.glue.monthly_update import build_worker_wheels as b


def wheel(folder, name, tags='py3-none-any', version='1.0'):
    path = folder / f'{name.replace("-", "_")}-{version}-{tags}.whl'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('test.txt', name)
    return path


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / 'wheels'
    path.mkdir()
    for name in b.REQUIRED:
        wheel(path, name, 'cp311-cp311-manylinux_2_28_x86_64' if name == 'pyarrow' else 'py3-none-any')
    return path


def test_pack(folder, tmp_path):
    result = b.pack(folder, tmp_path)
    assert len(result['wheels']) == len(b.REQUIRED)
    assert result['runtime_import_tested'] is False
    assert result['archive_sha256'] == b.sha(tmp_path / result['archive'])
    assert (tmp_path / 'requirements.lock').read_text().count('--hash=sha256:') == len(b.REQUIRED)
    with zipfile.ZipFile(tmp_path / result['archive']) as z:
        assert set(z.namelist()) == {p.name for p in folder.iterdir()}


@pytest.mark.parametrize('tag', ['cp313-cp313-manylinux_2_28_x86_64', 'cp311-cp311-win_amd64', 'cp311-cp311-manylinux_2_35_x86_64', 'cp311-cp311-manylinux_2_28_aarch64'])
def test_reject_incompatible(folder, tag):
    wheel(folder, 'extra', tag)
    with pytest.raises(ValueError, match='INCOMPATIBLE_WHEEL'):
        b.inspect_wheels(folder)


def test_missing(folder):
    next(folder.glob('boto3-*')).unlink()
    with pytest.raises(ValueError, match='REQUIRED_WHEELS_MISSING'):
        b.inspect_wheels(folder)


def test_duplicate(folder):
    wheel(folder, 'boto3', version='2.0')
    with pytest.raises(ValueError, match='DUPLICATE_DISTRIBUTION'):
        b.inspect_wheels(folder)


def test_source_archive_rejected(folder):
    (folder / 'extra.tar.gz').write_bytes(b'not a wheel')
    with pytest.raises(ValueError, match='WHEEL_ONLY'):
        b.inspect_wheels(folder)


def test_no_overwrite(folder, tmp_path):
    out = tmp_path / 'escapehome-worker.gluewheels.zip'
    out.write_bytes(b'prior')
    with pytest.raises(FileExistsError):
        b.pack(folder, tmp_path)
    assert out.read_bytes() == b'prior'
