from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def seoul_admin_dong_codes() -> frozenset[str]:
    lines = Path(__file__).with_name("seoul_admin_dong_codes.txt").read_text(encoding="utf-8").splitlines()
    return frozenset(line for line in lines if line and not line.startswith("#"))
