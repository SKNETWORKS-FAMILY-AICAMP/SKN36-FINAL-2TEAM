"""Offline native runtime smoke check; no collectors, AWS requests or Glue runs."""
from __future__ import annotations

import argparse
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--worker-bundle', type=Path, required=True)
    p.add_argument('--worker-bundle-sha256', required=True)
    p.add_argument('--profile', choices=('pilot', 'rtms'), default='pilot')
    a = p.parse_args(argv)
    if sys.version_info[:2] != (3, 11) or platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise RuntimeError('LINUX_X86_64_PYTHON311_REQUIRED')
    import botocore.session
    import pyarrow as pa
    import pyarrow.parquet as pq
    # Inspect service models only: no credentials or network client required.
    session = botocore.session.get_session()
    model = session.get_service_model('s3')
    for operation, fields in {'PutObject': {'IfNoneMatch', 'ChecksumSHA256', 'ExpectedBucketOwner'},
                              'HeadObject': {'ChecksumMode', 'ExpectedBucketOwner'},
                              'GetObject': {'ChecksumMode', 'ExpectedBucketOwner'}}.items():
        if not fields <= set(model.operation_model(operation).input_shape.members):
            raise RuntimeError('S3_SDK_MODEL_INCOMPATIBLE: ' + operation)
    glue = session.get_service_model('glue')
    if 'JobRunQueuingEnabled' not in glue.operation_model('StartJobRun').input_shape.members:
        raise RuntimeError('GLUE_SDK_MODEL_INCOMPATIBLE')
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'smoke.parquet'
        table = pa.table({'id': [1, 2], 'name': ['a', 'b']})
        pq.write_table(table, path, compression='zstd')
        actual = pq.read_table(path)
        actual.validate(full=True)
        if not table.equals(actual):
            raise RuntimeError('PARQUET_ROUNDTRIP_FAILED')
    subprocess.run([sys.executable, str(Path(__file__).with_name('worker_bootstrap.py')),
                    '--worker-bundle', str(a.worker_bundle), '--worker-bundle-sha256', a.worker_bundle_sha256,
                    '--profile', a.profile, '--check-only'], check=True)
    print('S3 AND GLUE SDK MODELS: PASS')
    print('NATIVE PARQUET ROUNDTRIP: PASS')
    print('LINUX PYTHON 3.11 RUNTIME SMOKE CHECK: PASS')
    print('S3 WRITES: 0\nGLUE INVOCATIONS: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
