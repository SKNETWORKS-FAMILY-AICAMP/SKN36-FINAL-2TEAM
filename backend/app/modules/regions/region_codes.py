from functools import lru_cache
from pathlib import Path

from .admin_dongs import seoul_admin_dong_codes


@lru_cache(maxsize=1)
def seoul_region_codes() -> dict[str, frozenset[str]]:
    lines = Path(__file__).with_name("seoul_legal_region_codes.txt").read_text(encoding="utf-8").splitlines()
    codes = {line for line in lines if line and not line.startswith("#")}
    return {
        "SIGUNGU": frozenset(code for code in codes if len(code) == 5),
        "LEGAL_DONG": frozenset(code for code in codes if len(code) == 10),
        "ADMIN_DONG": seoul_admin_dong_codes(),
    }
