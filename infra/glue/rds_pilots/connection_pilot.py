from pyspark.context import SparkContext
from awsglue.context import GlueContext

glue = GlueContext(SparkContext.getOrCreate())

result = glue.create_dynamic_frame.from_options(
    connection_type="postgresql",
    connection_options={
        "useConnectionProperties": "true",
        "connectionName": "escapehome-rds-dev",
        "dbtable": "pg_catalog.pg_stat_ssl",
        "sampleQuery": """
            SELECT
                current_database() AS database_name,
                current_user AS db_user,
                ssl,
                version AS tls_version,
                has_schema_privilege(
                    current_user, 'etl_test', 'CREATE'
                ) AS can_create
            FROM pg_catalog.pg_stat_ssl
            WHERE pid = pg_backend_pid()
        """
    }
).toDF()

rows = result.collect()

if len(rows) != 1:
    raise RuntimeError("RDS_CONNECTION_RESULT_INVALID")

row = rows[0]

if row["ssl"] is not True:
    raise RuntimeError("SSL_REQUIRED")

if row["can_create"] is not True:
    raise RuntimeError("ETL_SCHEMA_PERMISSION_DENIED")

result.show(truncate=False)
print("RDS_CONNECTION_TEST: PASS")
