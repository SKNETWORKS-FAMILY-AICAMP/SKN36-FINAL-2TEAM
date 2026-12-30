from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..recommendations.repository import owned_completed_job_for_item
from ..notifications.rules import sync_contract_rule
from .management_models import ContractReminder, LeaseContract
from .management_schemas import ContractCreate, ContractData, ContractFields, ContractPage, ContractPatch
from .models import ContractDocument
from .storage import owned_document


def owned_contract(db: Session, owner: UUID, contract_id: UUID, *, lock: bool = False) -> LeaseContract:
    query = select(LeaseContract).where(LeaseContract.contract_id == contract_id, LeaseContract.owner_id == owner)
    row = db.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise ApiError(404, "CONTRACT_NOT_FOUND", "등록된 계약을 찾을 수 없습니다.")
    return row


def require_confirmed_document(doc: ContractDocument) -> None:
    if doc.status != "FIELDS_READY" or doc.verification_status != "PASSED" or not doc.confirmed or doc.fields is None:
        raise ApiError(409, "DOCUMENT_NOT_READY", "개인정보 검사, 승인 및 계약 필드 확인을 완료해 주세요.")


def contract_data(row: LeaseContract) -> ContractData:
    return ContractData(contract_id=row.contract_id, fields=row.fields,
                        notification_opt_in=row.notification_opt_in, version=row.version)


def list_contracts(db: Session, owner: UUID, limit: int, cursor: str | None) -> ContractPage:
    query = select(LeaseContract).where(LeaseContract.owner_id == owner)
    if cursor is not None:
        try:
            after = UUID(hex=cursor)
            if after.hex != cursor:
                raise ValueError
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "계약 목록 커서가 올바르지 않습니다.") from None
        query = query.where(LeaseContract.contract_id > after)
    rows = list(db.scalars(query.order_by(LeaseContract.contract_id).limit(limit + 1)))
    items = []
    for row in rows[:limit]:
        item = contract_data(row)
        item.fields.clauses = [clause for clause in item.fields.clauses if not isinstance(clause, str)]
        items.append(item)
    return ContractPage(items=items,
                        next_cursor=rows[limit - 1].contract_id.hex if len(rows) > limit else None)


def save_contract(db: Session, owner: UUID, body: ContractCreate) -> ContractData:
    if (body.fields is None) == (body.document_id is None):
        raise ApiError(422, "INVALID_CONTRACT_SOURCE", "확인된 문서 또는 직접 입력 필드 중 하나를 보내 주세요.")
    row = owned_contract(db, owner, body.contract_id, lock=True) if body.contract_id else None
    item = body.item_id
    fields = body.fields
    if body.document_id is not None:
        doc = owned_document(db, owner, body.document_id, lock=True)
        require_confirmed_document(doc)
        fields = ContractFields.model_validate(doc.fields)
        if item is None:
            item = doc.item_id
    if item is not None and owned_completed_job_for_item(db, owner, item) is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if row is None:
        row = LeaseContract(contract_id=uuid4(), owner_id=owner, version=0)
        db.add(row)
    row.document_id = body.document_id
    row.item_id = item
    row.fields = fields.model_dump(mode="json")
    row.notification_opt_in = body.notification_opt_in
    row.version += 1
    db.flush()
    _sync_reminder(db, row, fields)
    result = contract_data(row)
    db.commit()
    return result


def change_contract(db: Session, row: LeaseContract, body: ContractPatch) -> ContractData:
    if body.version != row.version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 계약 정보를 다시 조회해 주세요.")
    if body.fields is None and body.notification_opt_in is None:
        raise ApiError(422, "INVALID_CONTRACT_FIELDS", "수정할 항목을 보내 주세요.")
    try:
        updates = body.fields.model_dump(mode="json", exclude_unset=True) if body.fields else {}
        fields = ContractFields.model_validate(row.fields | updates)
    except ValidationError:
        raise ApiError(422, "INVALID_CONTRACT_FIELDS", "계약 항목을 확인해 주세요.") from None
    row.fields = fields.model_dump(mode="json")
    if body.notification_opt_in is not None:
        row.notification_opt_in = body.notification_opt_in
    row.version += 1
    _sync_reminder(db, row, fields)
    result = contract_data(row)
    db.commit()
    return result


def _sync_reminder(db: Session, row: LeaseContract, fields: ContractFields) -> None:
    sync_contract_rule(db, row.owner_id, row.contract_id, fields.end_date if row.notification_opt_in else None)
    reminder = db.get(ContractReminder, row.contract_id)
    if not row.notification_opt_in or fields.end_date is None:
        if reminder is not None:
            db.delete(reminder)
        return
    if reminder is None:
        db.add(ContractReminder(contract_id=row.contract_id, due_on=fields.end_date))
    else:
        reminder.due_on = fields.end_date
