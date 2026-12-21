import argparse
from datetime import date

from data.common.pipeline import run_pipeline
from data.common.promotion import token
from data.handling.finance import (
    run_finance_handling as finance,
    generate_finance_metadata as finance_meta,
    generate_finance_validation as finance_validate,
    generate_finance_docs as finance_docs,
)
from data.handling.legal import (
    run_legal_handling as legal,
    generate_legal_metadata as legal_meta,
    run_contract_handling as contract,
    generate_contract_metadata as contract_meta,
)


def main(dataset, previous, legal_id=None, reference_date=None,
         preprocess_run=None):
    token(previous)

    if preprocess_run:
        token(preprocess_run)

        if dataset != "legal_rag":
            raise ValueError("Preprocessing run is legal_rag only")

    if dataset == "legal_rag" and reference_date is None:
        raise ValueError("Reference date required")

    if dataset == "contract_risk":
        token(legal_id)

    def handle(ctx):
        run = ctx["run_id"]

        if dataset == "finance_legal":
            finance.main()
        elif dataset == "legal_rag":
            legal.main(
                reference_date, run_id=run,
                preprocess_run=preprocess_run,
            )
        elif dataset == "contract_risk":
            contract.run(legal_id, run_id=run)

        return {"status": "PASS"}

    def finalize(ctx):
        run = ctx["run_id"]

        if dataset == "finance_legal":
            finance_meta.main(run)
            finance_validate.main(run, previous)
            finance_docs.main(run)
        elif dataset == "legal_rag":
            legal_meta.main(run, previous)
        elif dataset == "contract_risk":
            contract_meta.main(legal_id, run, previous)

    report = run_pipeline(
        dataset,
        {"handle": handle},
        finalize=finalize,
    )

    print("PIPELINE STATUS:", report["status"])
    print("FINAL RUN ID:", report["run_id"])
    print("BLOCKED:", report.get("blocked_dependencies", []))

    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", choices=[
        "finance_legal", "legal_rag", "contract_risk",
    ])
    parser.add_argument("--previous", required=True)
    parser.add_argument("--legal")
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--preprocess-run")

    args = parser.parse_args()
    main(args.dataset, args.previous, args.legal,
         args.date, args.preprocess_run)
