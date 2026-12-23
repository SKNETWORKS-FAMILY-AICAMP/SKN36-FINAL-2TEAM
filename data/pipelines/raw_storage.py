"""Immutable raw objects. S3 verifies the full SHA-256 checksum on single PUT."""
import base64
import hashlib
import re
from pathlib import Path

from botocore.exceptions import ClientError

MAX_BYTES = 4 * 1024**3  # conservative single-PUT limit; multipart is not implemented


def digest(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(block)
            h.update(block)
    return h.hexdigest(), size


class RawStorage:
    def __init__(self, client, bucket: str, owner: str):
        if not re.fullmatch(r'[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]', bucket):
            raise ValueError('Invalid S3 bucket')
        if not re.fullmatch(r'[0-9]{12}', owner):
            raise ValueError('S3_RAW_BUCKET_OWNER must be a 12-digit AWS account ID')
        self.client = client
        self.common = dict(Bucket=bucket, ExpectedBucketOwner=owner)

    def check(self):
        self.client.head_bucket(**self.common)

    def _head(self, key):
        try:
            return self.client.head_object(**self.common, Key=key, ChecksumMode='ENABLED')
        except ClientError as exc:
            if exc.response['Error']['Code'] in ('404', 'NoSuchKey', 'NotFound'):
                return None
            raise

    def put(self, key: str, path: Path, sha: str, size: int) -> str:
        if not key.startswith('raw/') or '..' in key.split('/'):
            raise ValueError('Only raw/ keys are accepted')
        if not 0 < size <= MAX_BYTES:
            raise ValueError('Empty or oversized file; single PUT supports up to 4 GiB in this phase')
        checksum = base64.b64encode(bytes.fromhex(sha)).decode('ascii')

        def verify(head):
            if head is None or head.get('ContentLength') != size or head.get('ChecksumSHA256') != checksum:
                raise ValueError('S3 object checksum/size mismatch')

        head = self._head(key)
        if head is not None:
            verify(head)
            return 'REUSED'
        try:
            with path.open('rb') as stream:
                self.client.put_object(
                    **self.common, Key=key, Body=stream, ContentLength=size,
                    ChecksumSHA256=checksum, IfNoneMatch='*',
                )
        except ClientError as exc:
            if exc.response['Error']['Code'] not in ('412', 'PreconditionFailed'):
                raise
            verify(self._head(key))
            return 'REUSED'
        verify(self._head(key))
        return 'UPLOADED'
