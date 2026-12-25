"""Build a Glue 5.0 Linux CPython 3.11 wheel archive locally. No AWS calls."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

from packaging.tags import cpython_tags, compatible_tags
from packaging.utils import parse_wheel_filename

PLATFORMS = tuple(f'manylinux_2_{n}_x86_64' for n in range(34, 16, -1)) + (
    'manylinux2014_x86_64', 'manylinux2010_x86_64', 'manylinux1_x86_64')
REQUIRED = {'boto3', 'botocore', 'pyarrow', 'requests', 'python-dotenv', 'tzdata', 'openpyxl', 'pyyaml'}
REQUIREMENTS = Path(__file__).with_name('requirements_worker.in')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def inspect_wheels(folder):
    supported = set(cpython_tags((3, 11), abis=['cp311'], platforms=PLATFORMS))
    supported.update(compatible_tags((3, 11), interpreter='cp311', platforms=PLATFORMS))
    records = {}
    for path in sorted(folder.iterdir()):
        require(path.is_file() and not path.is_symlink() and path.suffix == '.whl', 'WHEEL_ONLY')
        name, version, _, tags = parse_wheel_filename(path.name)
        require(bool(tags & supported), 'INCOMPATIBLE_WHEEL: ' + path.name)
        require(name not in records, 'DUPLICATE_DISTRIBUTION: ' + name)
        require(path.stat().st_size > 0 and zipfile.is_zipfile(path), 'INVALID_WHEEL: ' + path.name)
        records[name] = dict(name=name, version=str(version), filename=path.name, sha256=sha(path), bytes=path.stat().st_size)
    require(REQUIRED <= set(records), 'REQUIRED_WHEELS_MISSING')
    return list(records.values())


def pack(folder, output):
    records = inspect_wheels(folder)
    archive = output / 'escapehome-worker.gluewheels.zip'
    with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_STORED) as z:
        for item in sorted(records, key=lambda x: x['filename']):
            p = folder / item['filename']
            require(sha(p) == item['sha256'], 'WHEEL_CHANGED')
            # Store wheel bytes unchanged, flat at archive root.
            info = zipfile.ZipInfo(p.name)
            info.external_attr = 0o100644 << 16
            with p.open('rb') as source, z.open(info, 'w') as dest:
                import shutil
                shutil.copyfileobj(source, dest, 1024 * 1024)
    with zipfile.ZipFile(archive) as z:
        require(set(z.namelist()) == {r['filename'] for r in records}, 'ARCHIVE_FILE_SET_MISMATCH')
        for r in records:
            with z.open(r['filename']) as f:
                require(hashlib.file_digest(f, 'sha256').hexdigest() == r['sha256'], 'ARCHIVE_WHEEL_CHECKSUM_MISMATCH')
    lock = ''.join(f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}\n" for r in sorted(records, key=lambda x: x['name']))
    (output / 'requirements.lock').write_text(lock, encoding='utf-8')
    report = {'scope': 'GLUE_5_0_CP311_LINUX_X86_64_WHEEL_ARTIFACT', 'wheels': records,
              'archive': archive.name, 'archive_sha256': sha(archive), 'runtime_import_tested': False,
              's3_writes': 0, 'glue_invocations': 0, 'rds_writes': 0}
    (output / 'wheel_manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output-dir', required=True, type=Path)
    p.add_argument('--requirements', type=Path, default=REQUIREMENTS)
    a = p.parse_args(argv)
    out = a.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=False)
    wheels = out / 'wheels'
    wheels.mkdir()
    cmd = [sys.executable, '-m', 'pip', '--isolated', '--disable-pip-version-check', 'download',
           '--only-binary=:all:', '--python-version', '3.11', '--implementation', 'cp', '--abi', 'cp311',
           '--dest', str(wheels), '--index-url', 'https://pypi.org/simple', '-r', str(a.requirements.resolve())]
    for platform in PLATFORMS:
        cmd.extend(('--platform', platform))
    subprocess.run(cmd, check=True, shell=False)
    result = pack(wheels, out)
    print('GLUE WHEEL ARCHIVE: PASS')
    print('WHEELS:', len(result['wheels']))
    print('SHA256:', result['archive_sha256'])
    print('OUTPUT:', out / result['archive'])
    print('RUNTIME IMPORT TESTED: False\nS3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
