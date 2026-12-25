"""Retry-enabled, unattended S3 source verification."""

import sys

from data.common.db_load_retry import (
    ExecutionJournal,
    run_with_retry,
)
from data.pipelines import verify_db_source


def main():

    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        verify_db_source.main()
        return 0

    journal = ExecutionJournal()

    print("RUN ID:", journal.run_id)
    print("JOURNAL:", journal.path)

    try:
        run_with_retry(
            verify_db_source.main,
            journal=journal,
            operation="s3_source_verification",
            replay_safe=True,
            max_attempts=3,
        )

    except Exception as exc:

        print(
            "SOURCE CHECK FAILED:",
            type(exc).__name__,
            file=sys.stderr,
        )

        return 1

    print("SOURCE CHECK: PASS")
    print("PERSISTENT DB WRITE: NONE")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
