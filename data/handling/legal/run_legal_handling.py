import sys
import subprocess
from datetime import date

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


def main(reference_date):
    root = STAGING_DIR / "runs"
    before = set(root.glob("*"))

    run("handle_laws", reference_date.isoformat())

    created = set(root.glob("*")) - before

    if len(created) != 1:
        raise ValueError("Cannot identify new run directory")

    run_id = created.pop().name

    for handler in HANDLERS:
        print(f"\n=== {handler} ===", flush=True)
        run(handler, run_id)

    print("\nLEGAL HANDLING: PASS")
    print(f"RUN ID: {run_id}")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]))