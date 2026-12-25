"""Transactional load history management."""

from uuid import UUID

from data.common.db_loader import load_base_rates


def load_with_history(
    conn,
    rows,
    *,
    run_id: UUID,
    source_key: str,
    source_sha256: str,
):
    """Load data and record successful ingestion atomically.

    Source approval and checksum verification must precede
    this function.
    """

    if not source_key:
        raise ValueError("Missing source key")

    with conn.transaction():

        result = load_base_rates(conn, rows)

        conn.execute(
            """
            INSERT INTO dev_ingest.load_history (
                run_id,
                dataset_id,
                source_key,
                source_sha256,
                copied,
                changed,
                verified
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                run_id,
                "base_rate_history",
                source_key,
                source_sha256,
                result["copied"],
                result["changed"],
                result["verified"],
            ),
        )

    return {
        **result,
        "run_id": str(run_id),
        "dataset_id": "base_rate_history",
    }
