"""Generic transactional PostgreSQL COPY and UPSERT loader."""

from uuid import uuid4

from psycopg import sql


def load_rows(
    conn,
    *,
    schema,
    table,
    columns,
    primary_keys,
    rows,
):
    columns = tuple(columns)
    primary_keys = tuple(primary_keys)

    if not columns or len(set(columns)) != len(columns):
        raise ValueError("INVALID_COLUMNS")

    if (
        not primary_keys
        or len(set(primary_keys)) != len(primary_keys)
        or not set(primary_keys).issubset(columns)
    ):
        raise ValueError("INVALID_PRIMARY_KEYS")

    values = tuple(
        col for col in columns
        if col not in primary_keys
    )

    if not values:
        raise ValueError("NO_VALUE_COLUMNS")

    target = sql.Identifier(schema, table)

    stage_name = f"stage_{uuid4().hex}"
    stage = sql.Identifier(stage_name)
    temp = sql.Identifier("pg_temp", stage_name)

    column_sql = sql.SQL(", ").join(
        map(sql.Identifier, columns)
    )

    pk_sql = sql.SQL(", ").join(
        map(sql.Identifier, primary_keys)
    )

    update_sql = sql.SQL(", ").join(
        sql.SQL("{} = EXCLUDED.{}").format(
            sql.Identifier(col),
            sql.Identifier(col),
        )
        for col in values
    )

    changed_sql = sql.SQL(" OR ").join(
        sql.SQL("dst.{} IS DISTINCT FROM EXCLUDED.{}").format(
            sql.Identifier(col),
            sql.Identifier(col),
        )
        for col in values
    )

    join_sql = sql.SQL(" AND ").join(
        sql.SQL("src.{} = dst.{}").format(
            sql.Identifier(col),
            sql.Identifier(col),
        )
        for col in primary_keys
    )

    verify_sql = sql.SQL(" AND ").join(
        sql.SQL(
            "src.{} IS NOT DISTINCT FROM dst.{}"
        ).format(
            sql.Identifier(col),
            sql.Identifier(col),
        )
        for col in values
    )

    copied = 0

    with conn.transaction():
        with conn.cursor() as cur:

            # Reuse the target column types.
            cur.execute(
                sql.SQL("""
                    CREATE TEMP TABLE {}
                    ON COMMIT DROP
                    AS SELECT {} FROM {}
                    WITH NO DATA
                """).format(stage, column_sql, target)
            )

            # Reject duplicate and NULL primary keys.
            cur.execute(
                sql.SQL("""
                    ALTER TABLE {}
                    ADD PRIMARY KEY ({})
                """).format(temp, pk_sql)
            )

            with cur.copy(
                sql.SQL("""
                    COPY {} ({}) FROM STDIN
                """).format(temp, column_sql)
            ) as copy:

                for row in rows:
                    row = tuple(row)

                    if len(row) != len(columns):
                        raise ValueError(
                            "ROW_COLUMN_COUNT_MISMATCH"
                        )

                    copy.write_row(row)
                    copied += 1

            if copied == 0:
                raise ValueError("EMPTY_DATASET")

            # Update only genuinely changed records.
            cur.execute(
                sql.SQL("""
                    INSERT INTO {} AS dst ({})
                    SELECT {} FROM {}
                    WHERE TRUE
                    ON CONFLICT ({})
                    DO UPDATE SET {}
                    WHERE {}
                """).format(
                    target,
                    column_sql,
                    column_sql,
                    temp,
                    pk_sql,
                    update_sql,
                    changed_sql,
                )
            )

            changed = cur.rowcount

            cur.execute(
                sql.SQL("""
                    SELECT COUNT(*)
                    FROM {} AS src
                    JOIN {} AS dst ON {}
                    WHERE {}
                """).format(
                    temp,
                    target,
                    join_sql,
                    verify_sql,
                )
            )

            verified = cur.fetchone()[0]

            if verified != copied:
                raise RuntimeError(
                    "DB_VERIFICATION_FAILED"
                )

            cur.execute(
                sql.SQL("DROP TABLE {}").format(temp)
            )

    return {
        "status": "PASS",
        "target": f"{schema}.{table}",
        "copied": copied,
        "changed": changed,
        "unchanged": copied - changed,
        "verified": verified,
    }
