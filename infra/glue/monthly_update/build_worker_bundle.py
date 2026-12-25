"""Build a code-only worker bundle from explicit local repository files. No AWS."""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import zipfile

from infra.glue.monthly_update.worker_bootstrap import FILES, PROFILES, MANIFEST, MAX_BYTES, digest, require


def build(root, out, *, profile="pilot"):
    require(profile in PROFILES, "UNKNOWN_BUNDLE_PROFILE")
    selected, scope = PROFILES[profile]
    root, out = root.resolve(), out.resolve()
    require(root.is_dir(), 'REPOSITORY_ROOT_REQUIRED')
    files = {}
    # Validate all files before creating output; reject paths through symlinks.
    for name in sorted(selected):
        path = root / name
        require(path.is_file() and path.resolve() == path, 'MISSING_OR_UNSAFE_SOURCE: ' + name)
        require(path.stat().st_size <= MAX_BYTES, 'SOURCE_TOO_LARGE')
        payload = path.read_bytes()
        if path.suffix == '.py':
            ast.parse(payload.decode('utf-8-sig'), filename=name, feature_version=(3, 11))
        else:
            json.loads(payload)
        files[name] = payload
    manifest = {'version': 1, 'scope': scope, 'files': {
        name: {'sha256': digest(data), 'bytes': len(data)} for name, data in files.items()}}
    files[MANIFEST] = json.dumps(manifest, sort_keys=True, indent=2).encode()
    require(sum(map(len, files.values())) <= MAX_BYTES, 'BUNDLE_TOO_LARGE')
    out.parent.mkdir(parents=True, exist_ok=True)
    # Deterministic archive: same file bytes yield the same digest. No overwrite.
    created = False
    try:
        with out.open('xb') as stream:
            created = True
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                for name, data in sorted(files.items()):
                    entry = zipfile.ZipInfo(name)
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    entry.external_attr = 0o100600 << 16
                    z.writestr(entry, data)
        require(out.stat().st_size <= MAX_BYTES, 'BUNDLE_TOO_LARGE')
    except BaseException:
        if created:
            out.unlink(missing_ok=True)
        raise
    return digest(out.read_bytes())


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo-root', type=Path, default=Path.cwd())
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--profile', choices=sorted(PROFILES), default='pilot')
    a = p.parse_args(argv)
    sha = build(a.repo_root, a.output, profile=a.profile)
    print('WORKER SOURCE BUNDLE: PASS')
    print('PROFILE:', a.profile)
    print('FILES:', len(PROFILES[a.profile][0]))
    print('PYTHON 3.11 SYNTAX CHECK: PASS')
    print('SHA256:', sha)
    print('OUTPUT:', a.output)
    print('S3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
