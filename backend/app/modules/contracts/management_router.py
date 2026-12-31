from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse
from ...db.v08 import uses_v08
from . import v08_analysis, v08_management
from .analysis import queue_analysis, read_analysis
from .management import change_contract, list_contracts, owned_contract, save_contract
from .management_schemas import (
    ContractCreate, ContractFields, ContractPage, ContractPatch, ContractVersion, DocumentAnalysisResult,
    QueuedAnalysis, RegisteredAnalysisResult, SavedContract, StandardComparison,
)
from .router import _reply
from .standard import compare_standard, load_standard
from .storage import owned_document


router = APIRouter(
    prefix="/contracts", tags=["contracts"],
    responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422, 503)},
)


@router.post("/documents/{document_id}/clause-analysis", status_code=202, operation_id="analyzeContractDocument")
def analyze_document(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
                     user: CurrentUser) -> SuccessResponse[QueuedAnalysis]:
    if uses_v08(db):
        return _reply(request, response, v08_analysis.queue(db, user.user_id, document_id,
                      request.app.state.settings, is_document=True))
    doc = owned_document(db, user.user_id, document_id, lock=True)
    return _reply(request, response, queue_analysis(db, doc, request.app.state.settings))


@router.get("/documents/{document_id}/clause-analysis", operation_id="getContractDocumentAnalysis")
def get_document_analysis(document_id: UUID, request: Request, response: Response, db: DatabaseSession,
                          user: CurrentUser) -> SuccessResponse[DocumentAnalysisResult]:
    if uses_v08(db):
        return _reply(request, response, v08_analysis.read(db, user.user_id, document_id, is_document=True))
    doc = owned_document(db, user.user_id, document_id)
    return _reply(request, response, read_analysis(db, doc))


@router.post("", status_code=201, operation_id="saveLeaseContract")
def create_contract(body: ContractCreate, request: Request, response: Response, db: DatabaseSession,
                    user: CurrentUser) -> SuccessResponse[SavedContract]:
    if uses_v08(db):
        data = v08_management.save_contract(db, user.user_id, body, request.app.state.settings.database_contract_fields_key)
        return _reply(request, response, SavedContract(contract=data))
    return _reply(request, response, SavedContract(contract=save_contract(db, user.user_id, body)))


@router.get("", operation_id="listLeaseContracts", responses={400: {"model": ErrorResponse}})
def get_contracts(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                  cursor: Annotated[str | None, Query(max_length=64)] = None,
                  limit: Annotated[int, Query(ge=1, le=100)] = 20) -> SuccessResponse[ContractPage]:
    list_owned = v08_management.list_contracts if uses_v08(db) else list_contracts
    return _reply(request, response, list_owned(db, user.user_id, limit, cursor))


@router.patch("/{contract_id}", operation_id="updateLeaseContract")
def patch_contract(contract_id: UUID, body: ContractPatch, request: Request, response: Response,
                   db: DatabaseSession, user: CurrentUser) -> SuccessResponse[SavedContract]:
    if uses_v08(db):
        data = v08_management.change_contract(db, user.user_id, contract_id, body,
                                               request.app.state.settings.database_contract_fields_key)
        return _reply(request, response, SavedContract(contract=data))
    contract = owned_contract(db, user.user_id, contract_id, lock=True)
    return _reply(request, response, SavedContract(contract=change_contract(db, contract, body)))


@router.delete("/{contract_id}", status_code=204, operation_id="deleteLeaseContract")
def delete_contract(contract_id: UUID, db: DatabaseSession, user: CurrentUser) -> Response:
    if uses_v08(db):
        v08_management.delete_contract(db, user.user_id, contract_id)
    else:
        contract = owned_contract(db, user.user_id, contract_id, lock=True)
        db.delete(contract)
        db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/{contract_id}/clause-analysis", status_code=202, operation_id="analyzeLeaseContract")
def analyze_contract(contract_id: UUID, body: ContractVersion, request: Request, response: Response,
                     db: DatabaseSession, user: CurrentUser) -> SuccessResponse[QueuedAnalysis]:
    if uses_v08(db):
        return _reply(request, response, v08_analysis.queue(db, user.user_id, contract_id,
                      request.app.state.settings, is_document=False, expected_version=body.version))
    contract = owned_contract(db, user.user_id, contract_id, lock=True)
    return _reply(request, response, queue_analysis(db, contract, request.app.state.settings,
                                                    expected_version=body.version))


@router.get("/{contract_id}/clause-analysis", operation_id="getLeaseContractAnalysis")
def get_contract_analysis(contract_id: UUID, request: Request, response: Response, db: DatabaseSession,
                          user: CurrentUser) -> SuccessResponse[RegisteredAnalysisResult]:
    if uses_v08(db):
        return _reply(request, response, v08_analysis.read(db, user.user_id, contract_id, is_document=False))
    contract = owned_contract(db, user.user_id, contract_id)
    return _reply(request, response, read_analysis(db, contract))


@router.get("/{contract_id}/standard-comparison", operation_id="compareLeaseContractWithStandard")
def get_standard_comparison(contract_id: UUID, request: Request, response: Response,
                            db: DatabaseSession, user: CurrentUser) -> SuccessResponse[StandardComparison]:
    fields = (v08_management.review_fields(db, user.user_id, contract_id) if uses_v08(db) else
              ContractFields.model_validate(owned_contract(db, user.user_id, contract_id).fields))
    catalog = load_standard(request.app.state.settings.contract_standard_catalog)
    return _reply(request, response, compare_standard(fields, catalog))
