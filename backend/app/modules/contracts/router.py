from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import v08_documents
from . import service
from .schemas import (
    ApproveMask, DocumentConsent, DocumentFields, DocumentQueued, DocumentStatus, ExtractionQueued, MaskApproved,
    MaskStatus, StartExtraction, UpdateFields,
)
from .storage import owned_document


router = APIRouter(
    prefix="/contracts/documents", tags=["contracts"],
    responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 410, 422, 503)},
)
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_BODY_BYTES = MAX_FILE_BYTES + 16 * 1024
FILE_SIGNATURES = {
    "application/pdf": b"%PDF-",
    "image/png": b"\x89PNG\r\n\x1a\n",
    "image/jpeg": b"\xff\xd8\xff",
}


class UploadTooLarge(MultiPartException):
    pass


class InMemoryMultipartParser(MultiPartParser):
    spool_max_size = MAX_BODY_BYTES


async def _bounded_upload(request: Request):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise UploadTooLarge("Upload limit exceeded")
        yield chunk


async def _read_upload(request: Request) -> tuple[bytes, DocumentConsent, UUID | None, UUID | None]:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise ApiError(415, "UNSUPPORTED_DOCUMENT_FORMAT", "계약서 파일을 multipart 형식으로 보내 주세요.")
    parser = InMemoryMultipartParser(request.headers, _bounded_upload(request), max_files=1, max_fields=3,
                                    max_part_size=4096)
    try:
        form = await parser.parse()
    except UploadTooLarge:
        raise _too_large() from None
    except (MultiPartException, ValueError):
        raise ApiError(422, "INVALID_DOCUMENT_UPLOAD", "계약서 파일과 동의 정보를 확인해 주세요.") from None
    try:
        if len(form.multi_items()) != len(form) or set(form) - {"file", "consent", "item_id", "replace_document_id"}:
            raise ApiError(422, "INVALID_DOCUMENT_UPLOAD", "계약서 파일과 동의 정보를 확인해 주세요.")
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise ApiError(422, "INVALID_DOCUMENT_UPLOAD", "계약서 파일을 선택해 주세요.")
        consent = form.get("consent")
        try:
            parsed_consent = DocumentConsent.model_validate_json(consent)
            item = UUID(form["item_id"]) if "item_id" in form else None
            replacement = UUID(form["replace_document_id"]) if "replace_document_id" in form else None
        except (ValidationError, ValueError, TypeError):
            raise ApiError(422, "INVALID_DOCUMENT_UPLOAD", "계약서 동의 정보와 식별자를 확인해 주세요.") from None
        content = await upload.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise _too_large()
        signature = FILE_SIGNATURES.get(upload.content_type)
        if signature is None or not content.startswith(signature):
            raise ApiError(415, "UNSUPPORTED_DOCUMENT_FORMAT", "PDF, PNG 또는 JPEG 계약서를 올려 주세요.")
        return content, parsed_consent, item, replacement
    finally:
        await form.close()


def _too_large() -> ApiError:
    return ApiError(413, "DOCUMENT_TOO_LARGE", "10MiB 이하의 계약서를 올려 주세요.")


def _reply[T](request: Request, response: Response, data: T) -> SuccessResponse[T]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("", status_code=202, operation_id="uploadContractDocument",
             responses={413: {"model": ErrorResponse}, 415: {"model": ErrorResponse}},
             openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
                 "type": "object", "required": ["file", "consent"], "properties": {
                     "file": {"type": "string", "format": "binary"},
                     "consent": {"type": "string", "example": '{"accepted":true,"version":"v1"}'},
                     "item_id": {"type": "string", "format": "uuid"},
                     "replace_document_id": {"type": "string", "format": "uuid"},
                 },
             }}}}})
async def upload_document(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[DocumentQueued]:
    content, consent, item_id, replacement = await _read_upload(request)
    adapter = v08_documents if uses_v08(db) else service
    result = await run_in_threadpool(
        adapter.accept_upload, db, user.user_id, request.app.state.settings, content, consent, item_id, replacement,
    )
    return _reply(request, response, result)


@router.get("/{document_id}/status", operation_id="getContractDocumentStatus")
def get_document_status(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
                        user: CurrentUser) -> SuccessResponse[DocumentStatus]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.status(db, user.user_id, document_id))
    doc = owned_document(db, user.user_id, document_id)
    return _reply(request, response, service.get_status(doc))


@router.delete("/{document_id}", status_code=204, operation_id="deleteContractDocument")
def delete_document(document_id: UUID, request: Request, db: DatabaseSession, user: CurrentUser) -> Response:
    if uses_v08(db):
        v08_documents.delete_document(db, user.user_id, document_id, request.app.state.settings)
    else:
        doc = owned_document(db, user.user_id, document_id, lock=True)
        service.delete_document(db, doc, request.app.state.settings.contract_quarantine_dir)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/{document_id}/mask", status_code=202, operation_id="requestContractMaskCheck")
def request_mask(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
                 user: CurrentUser) -> SuccessResponse[DocumentQueued]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.request_mask(db, user.user_id, document_id))
    doc = owned_document(db, user.user_id, document_id)
    return _reply(request, response, service.request_check(doc))


@router.get("/{document_id}/mask", operation_id="getContractMaskCheck")
def get_mask(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
             user: CurrentUser) -> SuccessResponse[MaskStatus]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.mask(db, user.user_id, document_id))
    doc = owned_document(db, user.user_id, document_id)
    return _reply(request, response, service.get_mask(doc))


@router.post("/{document_id}/mask/approve", operation_id="approveContractMask")
def approve_mask(document_id: UUID, body: ApproveMask, request: Request, response: Response, db: DatabaseSession,
                 user: CurrentUser) -> SuccessResponse[MaskApproved]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.approve(db, user.user_id, document_id, body))
    doc = owned_document(db, user.user_id, document_id, lock=True)
    return _reply(request, response, service.approve_mask(db, doc, body))


@router.post("/{document_id}/extract", status_code=202, operation_id="extractContractFields")
def extract_fields(document_id: UUID, body: StartExtraction, request: Request, response: Response,
                   db: DatabaseSession, user: CurrentUser) -> SuccessResponse[ExtractionQueued]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.queue_extraction(db, user.user_id, document_id, body))
    doc = owned_document(db, user.user_id, document_id, lock=True)
    return _reply(request, response, service.queue_extraction(db, doc, body))


@router.get("/{document_id}/fields", operation_id="getContractFields")
def get_fields(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[DocumentFields]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.fields(db, user.user_id, document_id))
    doc = owned_document(db, user.user_id, document_id)
    return _reply(request, response, service.get_fields(doc))


@router.put("/{document_id}/fields", operation_id="updateContractFields")
def put_fields(document_id: UUID, body: UpdateFields, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[DocumentFields]:
    if uses_v08(db):
        return _reply(request, response, v08_documents.update_fields(db, user.user_id, document_id, body))
    doc = owned_document(db, user.user_id, document_id, lock=True)
    return _reply(request, response, service.update_fields(db, doc, body))
