import os
import sys
import argparse
import subprocess

from data.common.manifest import sha256_file
from data.handling.legal import (
    handle_contract_clauses,
    handle_contract_fields,
    handle_contract_relations,
    handle_contract_risk_rules,
    handle_contract_checklist,
    handle_contract_law_links,
)

ROOT = handle_contract_clauses.CONTRACT_STAGING / "runs"

OUTPUT_NAMES = (
    "contract_clause_master",
    "contract_field_master",
    "contract_special_terms",
    "contract_clause_relations",
    "contract_risk_types",
    "contract_risk_rules",
    "contract_checklist",
    "contract_law_links",
    "contract_rule_evidence_review",
)


def run(legal_run_id, run_id=None):
    run_id = handle_contract_clauses.main(
        legal_run_id, run_id=run_id
    )

    handle_contract_fields.main(legal_run_id, run_id)
    handle_contract_relations.main(run_id)
    handle_contract_risk_rules.main(run_id)
    handle_contract_checklist.main(legal_run_id, run_id)
    handle_contract_law_links.main(legal_run_id, run_id)

    subprocess.run(
        [
            sys.executable, "-m", "pytest",
            "data/tests/test_contract_handling.py", "-q",
        ],
        check=True,
        env={
            **os.environ,
            "LEGAL_RUN_ID": legal_run_id,
            "CONTRACT_RUN_ID": run_id,
        },
    )

    print("CONTRACT HANDLING: PASS")
    print("RUN ID:", run_id)

    return run_id


def hashes(run_id):
    output = ROOT / run_id

    expected = {f"{name}.jsonl" for name in OUTPUT_NAMES}
    actual = {p.name for p in output.glob("*.jsonl")}

    if expected != actual:
        raise ValueError("Output file mismatch")

    return {
        name: sha256_file(output / name)
        for name in sorted(expected)
    }


def main(legal_run_id, verify):
    first = run(legal_run_id)

    if verify:
        second = run(legal_run_id)

        before, after = hashes(first), hashes(second)

        for name in before:
            status = "PASS" if before[name] == after[name] else "FAIL"
            print(f"{name}: {status}")

        if before != after:
            raise ValueError("Reproducibility failed")

        print("FULL PIPELINE REPRODUCIBILITY: PASS")
        print("PREVIOUS RUN ID:", first)
        print("FINAL RUN ID:", second)

    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("legal_run_id")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()

    main(args.legal_run_id, args.verify)