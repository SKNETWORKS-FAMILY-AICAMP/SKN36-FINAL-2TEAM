"""Exclusive local batch mutation guard. A crash leaves an explicit recovery lock."""
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def batch_lock(folder):
    lock = Path(folder) / '.batch_mutation.lock'
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError('BATCH_LOCKED_REVIEW_REQUIRED') from None
    try:
        yield
    finally:
        lock.rmdir()
