from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import lifestyle, service, v08, v08_revisions
from .lifestyle_schemas import (
    AnalyzeConditions, AnalyzeRequest, AnalyzeResponse, ConditionsResponse, QuestionsRequest, QuestionsResponse,
    UpdateWeights, WeightsResponse,
)
from .schemas import (
    CalculateDesign, CalculationResponse, ConfirmDesignRevision, DesignCreate, DesignDetail, DesignList, DesignPatch,
    DesignResponse, DesignRevisionList, DesignRevisionResponse, ExpensesResponse, ExpensesUpdate, HousingResponse,
    HousingUpdate, LocationResponse, LocationUpdate, MissingExpensesResponse,
)
from .budget_limit_schemas import (
    BudgetLimitCalculationResponse,
)
from .lifestyle_schemas import (
    DraftQuestionsRequest,
    DraftQuestionsResponse,
    DraftAnalyzeRequest,
    DraftAnalyzeResponse,
)

from . import lifestyle_chat

from .lifestyle_schemas import (
    ChatLifestyleAnalyzeRequest,
    ChatLifestyleAnalyzeResponse,
)

router = APIRouter(
    prefix="/designs",
    tags=["designs"],
    responses={code: {"model": ErrorResponse} for code in (401, 422, 503)},
)
write_errors = {code: {"model": ErrorResponse} for code in (404, 409)}


@router.post("", status_code=201, operation_id="createDesign")
def create_design(body: DesignCreate, request: Request, response: Response,
                  db: DatabaseSession, user: CurrentUser) -> SuccessResponse[DesignResponse]:
    adapter = v08 if uses_v08(db) else service
    draft = adapter.create_design(db, user.user_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=DesignResponse(design=draft), meta=response_meta(request))


@router.get("", operation_id="listDesigns", responses={400: {"model": ErrorResponse}})
def list_designs(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                 limit: Annotated[int, Query(ge=1, le=100)] = 20,
                 cursor: Annotated[str | None, Query(max_length=512)] = None) -> SuccessResponse[DesignList]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.list_designs(db, user.user_id, limit, cursor, request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/{design_id}", operation_id="getDesign", responses={404: {"model": ErrorResponse}},
            response_model_exclude_unset=True)
def get_design(design_id: UUID, request: Request, response: Response,
               db: DatabaseSession, user: CurrentUser) -> SuccessResponse[DesignDetail]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.get_design(db, user.user_id, design_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.patch("/{design_id}", operation_id="updateDesign", responses=write_errors)
def update_design(design_id: UUID, body: DesignPatch, request: Request, response: Response,
                  db: DatabaseSession, user: CurrentUser) -> SuccessResponse[DesignResponse]:
    adapter = v08 if uses_v08(db) else service
    draft = adapter.update_design(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=DesignResponse(design=draft), meta=response_meta(request))


@router.put(
    "/{design_id}/expenses",
    operation_id="replaceExpenses",
    responses=write_errors,
    response_model_exclude_none=True,
)
def replace_expenses(design_id: UUID, body: ExpensesUpdate, request: Request, response: Response,
                     db: DatabaseSession, user: CurrentUser) -> SuccessResponse[ExpensesResponse]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.replace_expenses(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.put("/{design_id}/location", operation_id="setDesignLocation", responses=write_errors,
            response_model_exclude_none=True)
def set_location(design_id: UUID, body: LocationUpdate, request: Request, response: Response,
                 db: DatabaseSession, user: CurrentUser) -> SuccessResponse[LocationResponse]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.set_location(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.put("/{design_id}/housing-conditions", operation_id="setHousingConditions", responses=write_errors,
            response_model_exclude_none=True)
def set_housing(design_id: UUID, body: HousingUpdate, request: Request, response: Response,
                db: DatabaseSession, user: CurrentUser) -> SuccessResponse[HousingResponse]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.set_housing(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/{design_id}/missing-expenses/check", operation_id="checkMissingExpenses",
             responses={404: {"model": ErrorResponse}})
def check_missing_expenses(design_id: UUID, request: Request, response: Response,
                           db: DatabaseSession, user: CurrentUser) -> SuccessResponse[MissingExpensesResponse]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.check_missing_expenses(db, user.user_id, design_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))



@router.post(
    "/{design_id}/calculate",
    operation_id="calculateDesign",
    responses={
        **write_errors,
        502: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
    },
)
def calculate_design(
    design_id: UUID,
    body: CalculateDesign,
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[
    CalculationResponse | BudgetLimitCalculationResponse
]:
    provider = getattr(
        request.app.state,
        "budget_limit_provider",
        None,
    )

    adapter = v08_revisions if uses_v08(db) else service
    data = adapter.calculate_design(
        db,
        user.user_id,
        design_id,
        body,
        provider=provider,
    )

    response.headers["Cache-Control"] = "no-store"

    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )



@router.post("/{design_id}/revisions", status_code=201, operation_id="confirmDesignRevision", responses=write_errors)
def confirm_design_revision(
    design_id: UUID, body: ConfirmDesignRevision, request: Request, response: Response,
    db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[DesignRevisionResponse]:
    adapter = v08_revisions if uses_v08(db) else service
    revision = adapter.confirm_design_revision(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=DesignRevisionResponse(revision=revision), meta=response_meta(request))


@router.get("/{design_id}/revisions", operation_id="listDesignRevisions",
            responses={code: {"model": ErrorResponse} for code in (400, 404)})
def list_design_revisions(
    design_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(max_length=512)] = None,
) -> SuccessResponse[DesignRevisionList]:
    adapter = v08_revisions if uses_v08(db) else service
    data = adapter.list_revisions(db, user.user_id, design_id, limit, cursor, request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post(
    "/{design_id}/lifestyle/questions",
    operation_id="getLifestyleQuestions",
    responses={
        code: {"model": ErrorResponse}
        for code in (404, 409)
    },
)
def get_lifestyle_questions(
    design_id: UUID,
    body: QuestionsRequest | DraftQuestionsRequest,
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[
    DraftQuestionsResponse | QuestionsResponse
]:
    data = lifestyle.get_questions(
        db,
        user.user_id,
        design_id,
        body,
    )

    response.headers["Cache-Control"] = "no-store"

    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )


@router.post(
    "/{design_id}/lifestyle/analyze",
    operation_id="analyzeLifestyle",
    responses={
        code: {"model": ErrorResponse}
        for code in (404, 409, 429, 502, 504)
    },
)
def analyze_lifestyle(
    design_id: UUID,
    body: (
        AnalyzeRequest
        | AnalyzeConditions
        | DraftAnalyzeRequest
        | ChatLifestyleAnalyzeRequest
    ),
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[
    AnalyzeResponse
    | ConditionsResponse
    | DraftAnalyzeResponse
    | ChatLifestyleAnalyzeResponse
]:

    if isinstance(body, ChatLifestyleAnalyzeRequest):

        provider = getattr(
            request.app.state,
            "lifestyle_model_provider",
            None,
        )

        data = lifestyle_chat.analyze_chat_lifestyle(
            db,
            user.user_id,
            design_id,
            body,
            provider,
        )

    elif isinstance(body, DraftAnalyzeRequest):

        data = lifestyle.analyze_draft_lifestyle(
            db,
            user.user_id,
            design_id,
            body,
            request.app.state.lifestyle_ai,
        )

    elif isinstance(body, AnalyzeConditions):

        data = lifestyle.analyze_conditions(
            db,
            user.user_id,
            design_id,
            body,
        )

    else:

        data = lifestyle.analyze_lifestyle(
            db,
            user.user_id,
            design_id,
            body,
            request.app.state.lifestyle_ai,
        )

    response.headers["Cache-Control"] = "no-store"

    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )



@router.put("/{design_id}/weights", operation_id="updateWeights", responses=write_errors)
def update_weights(
    design_id: UUID, body: UpdateWeights, request: Request, response: Response,
    db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[WeightsResponse]:
    data = lifestyle.update_weights(db, user.user_id, design_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
