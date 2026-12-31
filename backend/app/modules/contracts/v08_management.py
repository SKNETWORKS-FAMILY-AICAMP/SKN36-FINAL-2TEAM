from datetime import datetime, time
from json import dumps, loads
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..notifications.rules import KST
from .management_schemas import ContractData, ContractFields, ContractPage


def _owned(db: Session, owner: UUID, contract_id: UUID, lock: bool = False):
    row = db.execute(text("SELECT * FROM contract.contracts WHERE user_id=:owner AND contract_id=:id"
                          + (" FOR UPDATE" if lock else "")), {"owner": owner, "id": contract_id}).one_or_none()
    if row is None:
        raise ApiError(404, "CONTRACT_NOT_FOUND", "등록된 계약을 찾을 수 없습니다.")
    return row


def _key(key: str) -> Fernet:
    if not key:
        raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "직접 입력한 특약의 암호화 키가 준비되지 않았습니다.")
    return Fernet(key.encode())


def _fields(row, *, key: str | None = None) -> ContractFields:
    values = list(row.api_clause_fields or [])
    if row.api_clause_text_cipher and key is not None:
        try:
            for index, content in loads(_key(key).decrypt(bytes(row.api_clause_text_cipher))):
                values.insert(index, content)
        except (InvalidToken, ValueError, TypeError):
            raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "저장된 특약을 읽을 수 없습니다.") from None
    return ContractFields(lease_type=row.api_lease_type or row.lease_type, deposit=row.deposit_won,
                          monthly_rent=row.rent_won, start_date=row.start_date, end_date=row.end_date, clauses=values)


def _data(row, *, key: str | None = None) -> ContractData:
    return ContractData(contract_id=row.contract_id, fields=_fields(row, key=key),
                        notification_opt_in=row.notification_opt_in, version=row.version)


def list_contracts(db: Session, owner: UUID, limit: int, cursor: str | None) -> ContractPage:
    params = {"owner": owner, "limit": limit + 1}
    condition = ""
    if cursor is not None:
        try:
            after = UUID(hex=cursor)
            if after.hex != cursor:
                raise ValueError
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "계약 목록 커서가 올바르지 않습니다.") from None
        params["after"] = after
        condition = " AND contract_id>:after"
    rows = db.execute(text("SELECT * FROM contract.contracts WHERE user_id=:owner" + condition
                           + " ORDER BY contract_id LIMIT :limit"), params).all()
    return ContractPage(items=[_data(row) for row in rows[:limit]],
                        next_cursor=rows[limit - 1].contract_id.hex if len(rows) > limit else None)


def _document(db: Session, owner: UUID, document_id: UUID):
    row = db.execute(text("""
        SELECT d.lease_type,d.deposit_won,d.rent_won,d.start_date,d.end_date,d.item_id,d.confirmed_at,d.approved_at,
               d.processing_state,d.version,d.file_deleted_at,s.fields
        FROM contract.contract_documents d LEFT JOIN contract.api_document_state s USING(user_id,document_id)
        WHERE d.user_id=:owner AND d.document_id=:id FOR UPDATE OF d
    """), {"owner": owner, "id": document_id}).one_or_none()
    if row is None:
        raise ApiError(404, "DOCUMENT_NOT_FOUND", "문서를 찾을 수 없습니다.")
    if row.confirmed_at is None or row.approved_at is None or row.processing_state != "EXTRACTED":
        raise ApiError(409, "DOCUMENT_NOT_READY", "개인정보 검사, 승인 및 계약 필드 확인을 완료해 주세요.")
    return row


def _sync_due(db: Session, row) -> None:
    params = {"owner": row.user_id, "contract": row.contract_id}
    if not row.notification_opt_in or row.end_date is None:
        db.execute(text("""
            DELETE FROM life.notification_rules WHERE user_id=:owner AND contract_id=:contract AND kind='CONTRACT_EXPIRY'
        """), params)
        return
    params["due"] = datetime.combine(row.end_date, time(9), KST)
    updated = db.execute(text("""
        UPDATE life.notification_rules SET next_at=:due,scheduled_at=:due,version=version+1,enabled=true
        WHERE user_id=:owner AND contract_id=:contract AND kind='CONTRACT_EXPIRY'
    """), params).rowcount
    if not updated:
        db.execute(text("""
            INSERT INTO life.notification_rules(user_id,contract_id,kind,title,next_at,scheduled_at,repeat_rule)
            VALUES (:owner,:contract,'CONTRACT_EXPIRY','계약 종료일',:due,:due,'ONCE')
        """), params)


def _persist(db: Session, owner: UUID, contract_id: UUID, fields: ContractFields, key: str, *,
             current, document_id, item_id, notification_opt_in: bool,
             replacement: tuple[UUID, int] | None = None):
    clauses = [x.model_dump(mode="json") for x in fields.clauses if not isinstance(x, str)]
    free_text = [(i, x) for i, x in enumerate(fields.clauses) if isinstance(x, str)]
    cipher = _key(key).encrypt(dumps(free_text).encode()) if free_text else None
    level = None if fields.lease_type is None else "JEONSE" if fields.lease_type == "JEONSE" else "MONTHLY"
    params = {"owner": owner, "id": contract_id, "document": document_id, "item": item_id, "notify": notification_opt_in,
              "lease": level, "api_lease": fields.lease_type, "deposit": fields.deposit, "rent": fields.monthly_rent,
              "start": fields.start_date, "end": fields.end_date, "clauses": dumps(clauses), "cipher": cipher}
    try:
        if current is None:
            db.execute(text("""
                INSERT INTO contract.contracts(user_id,contract_id,document_id,item_id,notification_opt_in,
                    lease_type,api_lease_type,deposit_won,rent_won,start_date,end_date,api_clause_fields,api_clause_text_cipher)
                VALUES (:owner,:id,:document,:item,:notify,:lease,:api_lease,:deposit,:rent,:start,:end,
                        CAST(:clauses AS jsonb),:cipher)
            """), params)
        else:
            db.execute(text("""
                UPDATE contract.contracts SET document_id=:document,item_id=:item,notification_opt_in=:notify,
                    lease_type=:lease,api_lease_type=:api_lease,deposit_won=:deposit,rent_won=:rent,start_date=:start,
                    end_date=:end,api_clause_fields=CAST(:clauses AS jsonb),api_clause_text_cipher=:cipher,version=version+1
                WHERE user_id=:owner AND contract_id=:id
            """), params)
        if replacement is not None:
            source, version = replacement
            db.execute(text("SELECT contract.consume_replacement_document(:id,:source,:version)"),
                       {"id": contract_id, "source": source, "version": version})
    except IntegrityError as exc:
        raise ApiError(422, "INVALID_CONTRACT_FIELDS", "문서와 계약 항목을 확인해 주세요.") from exc
    row = _owned(db, owner, contract_id)
    if current is None or (row.end_date, row.notification_opt_in) != (current.end_date, current.notification_opt_in):
        _sync_due(db, row)
    result = _data(row, key=key)
    db.commit()
    return result


def save_contract(db: Session, owner: UUID, body, key: str) -> ContractData:
    if (body.fields is None) == (body.document_id is None):
        raise ApiError(422, "INVALID_CONTRACT_SOURCE", "확인된 문서 또는 직접 입력 필드 중 하나를 보내 주세요.")
    row = _owned(db, owner, body.contract_id, True) if body.contract_id else None
    doc = _document(db, owner, body.document_id) if body.document_id else None
    fields = body.fields if doc is None else ContractFields(
        lease_type=doc.lease_type, deposit=doc.deposit_won, monthly_rent=doc.rent_won,
        start_date=doc.start_date, end_date=doc.end_date,
    )
    if doc is not None and doc.fields is not None:
        fields = ContractFields.model_validate(doc.fields)
    item = body.item_id or (doc.item_id if doc is not None else None)
    if item is not None and db.scalar(text(
        "SELECT item_id FROM reco.published WHERE user_id=:owner AND item_id=:item LIMIT 1"
    ), {"owner": owner, "item": item}) is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if doc is not None and doc.file_deleted_at is None:
        raise ApiError(409, "DOCUMENT_NOT_READY", "원본 계약서 정리가 끝난 뒤 등록해 주세요.")
    if doc is not None and row is None:
        contract_id = db.scalar(text("SELECT contract.register_document(:id,:version,:notify)"),
                                {"id": body.document_id, "version": doc.version, "notify": body.notification_opt_in})
        db.execute(text("""
            UPDATE contract.contracts SET item_id=:item,api_lease_type=:lease,api_clause_fields=CAST(:clauses AS jsonb)
            WHERE user_id=:owner AND contract_id=:id
        """), {"owner": owner, "id": contract_id, "item": item, "lease": fields.lease_type,
               "clauses": dumps([item.model_dump(mode="json") for item in fields.clauses if not isinstance(item, str)])})
        saved = _owned(db, owner, contract_id)
        _sync_due(db, saved)
        result = _data(saved, key=key)
        db.commit()
        return result
    return _persist(db, owner, row.contract_id if row else uuid4(), fields, key, current=row,
                    document_id=None, item_id=item, notification_opt_in=body.notification_opt_in,
                    replacement=(body.document_id, doc.version) if doc is not None else None)


def change_contract(db: Session, owner: UUID, contract_id: UUID, body, key: str) -> ContractData:
    row = _owned(db, owner, contract_id, True)
    if row.version != body.version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 계약 정보를 다시 조회해 주세요.")
    if body.fields is None and body.notification_opt_in is None:
        raise ApiError(422, "INVALID_CONTRACT_FIELDS", "수정할 항목을 보내 주세요.")
    try:
        values = body.fields.model_dump(exclude_unset=True) if body.fields else {}
        fields = ContractFields.model_validate(_fields(row, key=key).model_dump() | values)
    except ValidationError:
        raise ApiError(422, "INVALID_CONTRACT_FIELDS", "계약 항목을 확인해 주세요.") from None
    return _persist(db, owner, contract_id, fields, key, current=row, document_id=row.document_id, item_id=row.item_id,
                    notification_opt_in=row.notification_opt_in if body.notification_opt_in is None
                    else body.notification_opt_in)


def delete_contract(db: Session, owner: UUID, contract_id: UUID) -> None:
    _owned(db, owner, contract_id, True)
    db.execute(text("DELETE FROM contract.contracts WHERE user_id=:owner AND contract_id=:id"),
               {"owner": owner, "id": contract_id})
    db.commit()


def review_fields(db: Session, owner: UUID, contract_id: UUID) -> ContractFields:
    return _fields(_owned(db, owner, contract_id))
