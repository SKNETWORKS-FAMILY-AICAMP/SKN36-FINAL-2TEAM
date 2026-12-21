import sys
import subprocess
from datetime import date
from data.handling.legal import handle_laws
from data.common.manifest import new_run_id, file_entry, write_json_atomic
from data.common.promotion import DATA, token, verify
from data.handling.legal import handle_law_duplicates, handle_documents
from data.handling.legal.common import INTERIM_DIR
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


def main(reference_date, run_id=None, preprocess_run=None):
    run_id = run_id or new_run_id()

    snapshot = None

    if preprocess_run:
        token(preprocess_run)
        folder = INTERIM_DIR / "rental_laws/runs" / preprocess_run

        paths = [
            folder / f"rental_law_{g}_cleaned.jsonl"
            for g in handle_laws.GROUPS
        ] + [
            INTERIM_DIR / name
            for name in handle_law_duplicates.INPUTS
        ] + [
            INTERIM_DIR / f"{prefix}_{g}_cleaned.jsonl"
            for prefix, groups in handle_documents.GROUPS.items()
            for g in groups
        ]

        snapshot = {
            "preprocess_run_id": preprocess_run,
            "reference_date": reference_date.isoformat(),
            "preprocess_manifest": file_entry(folder / "manifest.json", DATA),
            "files": [file_entry(p, DATA) for p in sorted(paths)],
        }

    handle_laws.main(
        reference_date,
        run_id=run_id,
        preprocess_run=preprocess_run,
    )

    for handler in HANDLERS:
        print(f"\n=== {handler} ===", flush=True)
        run(handler, run_id)

    if snapshot:
        verify(DATA, snapshot["files"] + [snapshot["preprocess_manifest"]])
        write_json_atomic(
            STAGING_DIR / "runs" / run_id / "handling_inputs.json",
            snapshot,
        )

    print("\nLEGAL HANDLING: PASS")
    print(f"RUN ID: {run_id}")
    print("SERVICE ELIGIBILITY: PENDING")

    return run_id


if __name__ == "__main__":
    main(
        date.fromisoformat(sys.argv[1]),
        preprocess_run=sys.argv[2] if len(sys.argv) > 2 else None,
    )