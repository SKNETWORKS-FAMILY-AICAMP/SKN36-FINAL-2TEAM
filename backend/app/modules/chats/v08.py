from uuid import UUID, uuid4
from json import dumps
from collections import defaultdict

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.schemas import as_utc
from ..legal.guest import LegalCitation
from . import pagination
from .context import context_data, patch_entries
from .schemas import Chat, Message, Page
from .models import ChatSession, ChatTurn
from .assistant_public import AssistantPublicMetadata
from .session_policy import CHAT_TITLES, validate_chat_creation, validate_recommendation_context


KINDS = {"RECOMMENDATION": "RECOMMEND", "ASSISTANT": "ASSIST"}
TYPES = {value: key for key, value in KINDS.items()}


def _owned(db: Session, owner: UUID, chat_id: UUID, *, lock: bool = False):
    row = db.execute(text("""
        SELECT session_id AS chat_id,kind,title,design_id,updated_at,field_states,context_version
        FROM chat.sessions WHERE user_id=:owner AND session_id=:id
    """ + (" FOR UPDATE" if lock else "")), {"owner": owner, "id": chat_id}).one_or_none()
    if row is None:
        raise ApiError(404, "CHAT_NOT_FOUND", "대화를 찾을 수 없습니다.")
    return row


def _data(row) -> Chat:
    kind = TYPES[row.kind]
    return Chat(chat_id=row.chat_id, chat_type=kind, title=row.title or CHAT_TITLES[kind],
                design_id=row.design_id, updated_at=row.updated_at)


def create_chat(db: Session, owner: UUID, body) -> Chat:
    validate_chat_creation(body.chat_type, body.design_id, body.contract_id)
    if body.design_id is not None and db.scalar(text("""
        SELECT design_id FROM design.designs WHERE user_id=:owner AND design_id=:id
    """), {"owner": owner, "id": body.design_id}) is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "연결할 설계를 찾을 수 없습니다.")
    chat_id = uuid4()
    db.execute(text("""
        INSERT INTO chat.sessions(session_id,user_id,design_id,kind,step,title)
        VALUES (:id,:owner,:design,:kind,'START',:title)
    """), {"id": chat_id, "owner": owner, "design": body.design_id, "kind": KINDS[body.chat_type],
           "title": CHAT_TITLES[body.chat_type]})
    result = _data(_owned(db, owner, chat_id))
    db.commit()
    return result


def list_chats(db: Session, owner: UUID, chat_type, limit: int, cursor: str | None, secret: str):
    params = {"owner": owner, "limit": limit + 1}
    filters = "user_id=:owner"
    if chat_type is not None:
        if chat_type not in KINDS:
            return Page[Chat](items=[])
        filters += " AND kind=:kind"
        params["kind"] = KINDS[chat_type]
    if cursor is not None:
        params["updated"], params["id"] = pagination.chat_cursor_position(cursor, owner, chat_type, secret)
        filters += " AND (updated_at,session_id)<(:updated,:id)"
    rows = db.execute(text("SELECT session_id AS chat_id,kind,title,design_id,updated_at FROM chat.sessions "
                           f"WHERE {filters} ORDER BY updated_at DESC,session_id DESC LIMIT :limit"), params).all()
    return Page[Chat](items=[_data(row) for row in rows[:limit]],
                      next_cursor=pagination.chat_cursor(rows[limit - 1], owner, chat_type, secret)
                      if len(rows) > limit else None)


def get_context(db: Session, owner: UUID, chat_id: UUID):
    chat = _owned(db, owner, chat_id)
    validate_recommendation_context(TYPES[chat.kind])
    return context_data(chat.field_states, chat.context_version)


def update_context(db: Session, owner: UUID, chat_id: UUID, body):
    from json import dumps

    chat = _owned(db, owner, chat_id, lock=True)
    validate_recommendation_context(TYPES[chat.kind])
    if chat.context_version != body.version:
        raise ApiError(409, "CONTEXT_CONFLICT", "핵심 정보가 변경되었습니다. 최신 값을 조회해 주세요.")
    entries = patch_entries(chat.field_states, body)
    version = chat.context_version
    if entries != chat.field_states:
        version = db.scalar(text("""
            UPDATE chat.sessions SET field_states=CAST(:states AS jsonb),context_version=context_version+1,
                                     updated_at=now()
            WHERE user_id=:owner AND session_id=:id RETURNING context_version
        """), {"states": dumps(entries), "owner": owner, "id": chat_id})
    result = context_data(entries, version)
    db.commit()
    return result


def list_messages(db: Session, owner: UUID, chat_id: UUID, limit: int, cursor: str | None, secret: str):
    _owned(db, owner, chat_id)
    after = pagination.message_cursor_position(cursor, owner, chat_id, secret) if cursor is not None else 0
    rows = db.execute(text("""
        SELECT message_id,speaker,safe_text,created_at,seq,api_assistant_metadata FROM chat.messages
        WHERE user_id=:owner AND session_id=:id AND seq>:after AND speaker IN ('USER','ASSISTANT')
        ORDER BY seq LIMIT :limit
    """), {"owner": owner, "id": chat_id, "after": after, "limit": limit + 1}).all()
    page = rows[:limit]
    citations = _historical_citations(db, [
        row.message_id for row in page if row.speaker == "ASSISTANT" and row.api_assistant_metadata is None
    ])
    return Page[Message](
        items=[Message(message_id=row.message_id, role=row.speaker, content=row.safe_text,
                       created_at=as_utc(row.created_at),
                       **(AssistantPublicMetadata.model_validate(row.api_assistant_metadata).model_dump()
                          if row.api_assistant_metadata is not None else
                          {"citations": citations.get(row.message_id)})) for row in page],
        next_cursor=pagination.message_cursor(rows[limit - 1].seq, owner, chat_id, secret)
        if len(rows) > limit else None,
    )


def _historical_citations(db: Session, messages: list[UUID]) -> dict[UUID, list[LegalCitation]]:
    citations = defaultdict(list)
    if not messages:
        return citations
    rows = db.execute(text("SELECT * FROM chat.published_message_citations(CAST(:messages AS uuid[]))"),
                      {"messages": messages})
    for row in rows:
        if len(citations[row.message_id]) >= 30:
            continue
        try:
            citation = LegalCitation(source_id=str(row.citation_id), title=row.title, reference=row.reference,
                                     url=row.url, effective_date=row.effective_date)
        except ValidationError:
            continue
        citations[row.message_id].append(citation)
    return citations


def delete_chat(db: Session, owner: UUID, chat_id: UUID) -> None:
    _owned(db, owner, chat_id, lock=True)
    db.execute(text("DELETE FROM chat.sessions WHERE user_id=:owner AND session_id=:id"),
               {"owner": owner, "id": chat_id})
    db.commit()


def session_for_send(db: Session, owner: UUID, chat_id: UUID, *, lock: bool) -> ChatSession:
    row = _owned(db, owner, chat_id, lock=lock)
    tail = db.scalar(text("SELECT coalesce(max(seq),0) FROM chat.messages WHERE user_id=:owner AND session_id=:id"),
                     {"owner": owner, "id": chat_id})
    return ChatSession(chat_id=chat_id, user_id=owner, design_id=row.design_id,
                       chat_type=TYPES[row.kind], title=row.title or CHAT_TITLES[TYPES[row.kind]], updated_at=row.updated_at,
                       context_entries=row.field_states, context_version=row.context_version, last_turn=tail)


PAIR_SELECT = """
    SELECT u.session_id,u.seq,u.client_key,u.message_id AS user_id,a.message_id AS assistant_id,
           u.safe_text AS input,a.safe_text AS answer,u.created_at,a.api_request_digest,
           a.api_assistant_metadata,a.api_needs_clarification
    FROM chat.messages u JOIN chat.messages a ON a.user_id=u.user_id AND a.session_id=u.session_id
      AND a.seq=u.seq+1 AND a.speaker='ASSISTANT'
    WHERE u.session_id=:chat AND u.speaker='USER'
"""


def _turn(row) -> ChatTurn:
    try:
        message_id = UUID(row.client_key) if row.client_key else row.user_id
    except (ValueError, TypeError):
        message_id = row.user_id
    return ChatTurn(chat_id=row.session_id, turn_no=row.seq, client_message_id=message_id,
                    input_digest=row.api_request_digest or "", user_content=row.input, assistant_content=row.answer,
                    user_message_id=row.user_id, assistant_message_id=row.assistant_id, created_at=row.created_at,
                    needs_clarification=bool(row.api_needs_clarification), assistant_metadata=row.api_assistant_metadata)


def replay_turn(db: Session, chat_id: UUID, message_id: UUID) -> ChatTurn | None:
    row = db.execute(text(PAIR_SELECT + " AND u.client_key=:key"), {"chat": chat_id, "key": str(message_id)}).one_or_none()
    return _turn(row) if row else None


def recent_turns(db: Session, chat_id: UUID, last_seq: int, limit: int) -> list[ChatTurn]:
    rows = db.execute(text(PAIR_SELECT + " AND a.seq<=:end ORDER BY u.seq DESC LIMIT :limit"),
                      {"chat": chat_id, "end": last_seq, "limit": limit}).all()
    return [_turn(row) for row in reversed(rows)]


def save_turn(db: Session, chat: ChatSession, turn: ChatTurn) -> None:
    turn.user_message_id, turn.assistant_message_id = uuid4(), uuid4()
    common = {"owner": chat.user_id, "chat": chat.chat_id, "created": turn.created_at}
    db.execute(text("""
        INSERT INTO chat.messages(message_id,user_id,session_id,seq,speaker,safe_text,created_at,client_key,
                                  api_request_digest,api_assistant_metadata,api_needs_clarification)
        VALUES (:input_id,:owner,:chat,:input_seq,'USER',:input,:created,:key,NULL,NULL,NULL),
               (:output_id,:owner,:chat,:output_seq,'ASSISTANT',:output,:created,NULL,:fingerprint,
                CAST(:meta AS jsonb),:clarification)
    """), common | {"input_id": turn.user_message_id, "output_id": turn.assistant_message_id,
                    "input_seq": chat.last_turn, "output_seq": chat.last_turn + 1,
                    "input": turn.user_content, "output": turn.assistant_content,
                    "key": str(turn.client_message_id), "fingerprint": turn.input_digest,
                    "meta": dumps(turn.assistant_metadata) if turn.assistant_metadata is not None else None,
                    "clarification": turn.needs_clarification})
    db.execute(text("""
        UPDATE chat.sessions SET field_states=CAST(:states AS jsonb),context_version=:version,updated_at=:created
        WHERE user_id=:owner AND session_id=:chat
    """), common | {"states": dumps(chat.context_entries), "version": chat.context_version})
