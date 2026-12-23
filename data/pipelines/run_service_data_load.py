"""#123: validate a reviewed mapping and load a locally promoted release only."""
import argparse
import json
import os
import re
from pathlib import Path

from data.common.db_loading import Mapping, load

ROOT = Path(__file__).resolve().parents[2]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mapping', required=True, type=Path)
    p.add_argument('--batch-size', type=int, default=1000)
    p.add_argument('--apply', action='store_true', help='Explicit DB write; no writes without this flag')
    a = p.parse_args(argv)
    try:
        mapping = Mapping.parse(json.loads(a.mapping.read_text(encoding='utf-8-sig')))
        dsn = None
        if a.apply:
            from dotenv import load_dotenv
            load_dotenv(ROOT / '.env', override=False)
            dsn = os.getenv('ESCAPEHOME_DB_LOAD_DSN')
        result = load(mapping, ROOT / 'data', batch_size=a.batch_size, dsn=dsn, apply=a.apply)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        # Avoid revealing DSN, database details or row contents in logs.
        code = str(exc) if isinstance(exc, ValueError) and re.fullmatch('[A-Z0-9_]+', str(exc)) else type(exc).__name__
        print(f'LOAD BLOCKED: {code}')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
