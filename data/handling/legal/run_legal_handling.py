import sys
import subprocess
from datetime import date
from data.handling.legal import handle_laws
from data.common.manifest import new_run_id
from data.handling.legal.common import STAGING_DIR

HANDLERS = (
    "handle_law_duplicates",
    "handle_law_hierarchy",
    "handle_law_references",
    "handle_documents",
    "handle_document_quality",
    "build_rag_corpus",
)


def run(module, argument):
    subprocess.run([
        sys.executable, "-m",
        f"data.handling.legal.{module}",
        argument,
    ], check=True)


def main(reference_date, run_id=None):
    run_id = run_id or new_run_id()

    handle_laws.main(reference_date, run_id=run_id)

    for handler in HANDLERS:
        print(f"\n=== {handler} ===", flush=True)
        run(handler, run_id)

    print("\nLEGAL HANDLING: PASS")
    print(f"RUN ID: {run_id}")
    print("SERVICE ELIGIBILITY: PENDING")

    return run_id


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]))