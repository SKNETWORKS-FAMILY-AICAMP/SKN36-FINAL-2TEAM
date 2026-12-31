from sqlalchemy import text
from sqlalchemy.orm import Session

from ..api.errors import ApiError


def uses_v08(db: Session) -> bool:
    return db.info.get("schema_version") == "v08"


def ensure_service_role(db: Session, role: str) -> None:
    incompatible = [name for name in ("eh_r3_api", "eh_v08_identity", "eh_v08_document", "eh_r3_eraser", "eh_r3_worker")
                    if name != role]
    allowed = db.scalar(text("""
        SELECT current_user=session_user AND NOT rolsuper AND NOT rolbypassrls
          AND pg_has_role(oid, :role, 'MEMBER') AND NOT EXISTS (
              SELECT 1 FROM unnest(CAST(:incompatible AS text[])) AS denied(name)
              WHERE pg_has_role(oid,denied.name,'MEMBER')
          )
        FROM pg_catalog.pg_roles WHERE rolname=current_user
    """), {"role": role, "incompatible": incompatible})
    if not allowed:
        raise ApiError(503, "DATABASE_ROLE_UNAVAILABLE", "V08 서비스 전용 데이터베이스 역할을 확인해 주세요.")


def bind_actor(db: Session, user_id) -> None:
    # The caller must already have authenticated this UUID. The setting ends with the transaction.
    db.execute(text("SELECT set_config('app.user_id', :actor, true)"), {"actor": str(user_id)})
    if db.scalar(text("SELECT auth.actor()")) != user_id:
        raise ApiError(503, "DATABASE_ROLE_UNAVAILABLE", "회원 데이터베이스 역할을 확인해 주세요.")
