from uuid import uuid4
from decimal import Decimal

from pyspark.context import SparkContext
from awsglue.context import GlueContext
from awsglue.dynamicframe import DynamicFrame

glue = GlueContext(SparkContext.getOrCreate())
spark = glue.spark_session

table = f"etl_test.base_rate_pilot_{uuid4().hex[:12]}"

expected = [
    (1, "2026-01-01", Decimal("2.5000")),
    (2, "2026-02-01", Decimal("2.7500")),
    (3, "2026-03-01", Decimal("3.0000")),
]

df = spark.read.schema(
    "test_id INT, reference_date STRING, rate_pct DECIMAL(10,4)"
).json('s3://escapehome-processed-391891727266-ap-northeast-2-an/pilot/db_load_e2e/1798005835/input.jsonl')

if df.count() != 3:
    raise RuntimeError("S3_INPUT_COUNT_MISMATCH")

print("S3_INPUT_READ: PASS")

frame = DynamicFrame.fromDF(df, glue, "test_input")

options = {
    "useConnectionProperties": "true",
    "connectionName": "escapehome-rds-dev",
    "dbtable": table,
}

# PostgreSQL 적재
glue.write_dynamic_frame.from_options(
    frame=frame,
    connection_type="postgresql",
    connection_options=options,
)

# DB에서 다시 조회
loaded = glue.create_dynamic_frame.from_options(
    connection_type="postgresql",
    connection_options=options,
).toDF()

actual = [
    (row["test_id"], row["reference_date"], row["rate_pct"])
    for row in loaded.orderBy("test_id").collect()
]

if actual != expected:
    raise RuntimeError("READBACK_VALIDATION_FAILED")

loaded.show(truncate=False)

print(f"TABLE: {table}")
print(f"ROWS: {len(actual)}")
print("POSTGRESQL_WRITE: PASS")
print("POSTGRESQL_READBACK: PASS")
print("DATA_INTEGRITY: PASS")
