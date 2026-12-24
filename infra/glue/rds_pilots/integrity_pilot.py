import boto3
from uuid import uuid4
from py4j.protocol import Py4JJavaError
from pyspark.context import SparkContext
from awsglue.context import GlueContext

sc = SparkContext.getOrCreate()
glue = GlueContext(sc)
jvm = sc._jvm

# 기존 Glue Connection 자격 증명 재사용
conf = glue.extract_jdbc_conf("escapehome-rds-dev")

cert = "/tmp/rds-global-bundle.pem"

boto3.client("s3").download_file(
    "aws-glue-assets-391891727266-ap-northeast-2",
    "certificates/rds-global-bundle.pem",
    cert
)

props = jvm.java.util.Properties()
props.setProperty("user", conf["user"])
props.setProperty("password", conf["password"])
props.setProperty("sslmode", "verify-full")
props.setProperty("sslrootcert", cert)
props.setProperty("connectTimeout", "15")

conn = jvm.org.postgresql.Driver().connect(
    conf["fullUrl"], props
)

if conn is None:
    raise RuntimeError("JDBC_CONNECTION_FAILED")

conn.setAutoCommit(False)
stmt = conn.createStatement()
stmt.setQueryTimeout(30)

table = f"etl_test.integrity_{uuid4().hex[:12]}"
created = False

def scalar(sql):
    rs = stmt.executeQuery(sql)
    try:
        if not rs.next():
            raise RuntimeError("EMPTY_QUERY_RESULT")
        return rs.getString(1)
    finally:
        rs.close()

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

try:
    print("SSL_VERIFY_FULL: PASS")

    # 테스트 테이블 생성
    stmt.executeUpdate(f"""
        CREATE TABLE {table} (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            geom geometry(Point, 4326),
            embedding vector(3)
        )
    """)

    stmt.executeUpdate(f"""
        INSERT INTO {table}
        VALUES (
            1,
            'pilot',
            ST_SetSRID(ST_MakePoint(126.978, 37.5665), 4326),
            '[1,0,0]'::vector
        )
    """)

    conn.commit()
    created = True

    # PostGIS 적재 및 거리 검증
    require(
        scalar(f"SELECT ST_SRID(geom) FROM {table}") == "4326",
        "POSTGIS_SRID_FAILED"
    )

    distance = float(scalar(f"""
        SELECT ST_Distance(
            geom::geography,
            ST_SetSRID(
                ST_MakePoint(126.978, 37.5765), 4326
            )::geography
        ) FROM {table}
    """))

    require(1000 < distance < 1200, "POSTGIS_DISTANCE_FAILED")
    print(f"POSTGIS: PASS | distance={distance:.2f}m")

    # pgvector 적재 및 벡터 거리 검증
    vector_distance = float(scalar(f"""
        SELECT embedding <-> '[1,1,0]'::vector
        FROM {table}
    """))

    require(
        abs(vector_distance - 1.0) < 0.000001,
        "PGVECTOR_DISTANCE_FAILED"
    )

    print("PGVECTOR: PASS")

    # 동일 PK 반복 적재
    for _ in range(2):
        stmt.executeUpdate(f"""
            INSERT INTO {table} (id, name)
            VALUES (1, 'updated')
            ON CONFLICT (id)
            DO UPDATE SET name = EXCLUDED.name
        """)

    conn.commit()

    require(
        scalar(f"SELECT COUNT(*) FROM {table}") == "1",
        "UPSERT_DUPLICATION_FAILED"
    )

    require(
        scalar(f"SELECT name FROM {table} WHERE id=1") == "updated",
        "UPSERT_UPDATE_FAILED"
    )

    print("UPSERT: PASS")

    # 의도적으로 PK 중복 오류 발생
    stmt.executeUpdate(f"""
        UPDATE {table}
        SET name='rollback_test'
        WHERE id=1
    """)

    try:
        stmt.executeUpdate(f"""
            INSERT INTO {table} (id, name)
            VALUES (1, 'duplicate')
        """)
        raise RuntimeError("EXPECTED_CONSTRAINT_ERROR_MISSING")

    except Py4JJavaError as exc:
        conn.rollback()

        require(
            exc.java_exception.getSQLState() == "23505",
            "UNEXPECTED_DATABASE_ERROR"
        )

    require(
        scalar(f"SELECT name FROM {table} WHERE id=1") == "updated",
        "ROLLBACK_FAILED"
    )

    print("ROLLBACK: PASS")

finally:
    conn.rollback()

    try:
        if created:
            stmt.executeUpdate(f"DROP TABLE {table}")
            conn.commit()
            print("TEST_TABLE_CLEANUP: PASS")
    finally:
        stmt.close()
        conn.close()

print("RDS_INTEGRITY_TEST: PASS")
