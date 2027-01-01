
from typing import Annotated, Protocol

import httpx
from pydantic import Field, JsonValue, ValidationError

from ..api.errors import ApiError
from ..modules.chats.model_contract import (
    ModelMessage, ModelText,
    SupervisorRequest,
    SupervisorResponse,
)
from ..modules.chats.schemas import DraftInput
from ..modules.designs.schemas import DesignInput

from .model_http import ModelHttpClient


class RecommendationModelProvider(Protocol):
    """추천 모델 연동 인터페이스."""

    def respond(
        self,
        payload: SupervisorRequest,
    ) -> SupervisorResponse:
        ...


class WorkflowSupervisorRequest(DesignInput):
    user_message: ModelText
    messages: list[ModelMessage]
    current_step: Annotated[int, Field(ge=1, le=7)]
    user_context: dict[str, JsonValue]
    required_fields: list[str]
    latest_tool_result: dict[str, JsonValue] | None
    context_version: int


class WorkflowSupervisorResponse(DesignInput):
    message: ModelText
    extracted_values: dict[str, JsonValue]
    missing_fields: Annotated[list[str], Field(max_length=32)]
    updated_fields: Annotated[list[str], Field(max_length=32)]
    actions: Annotated[list[dict[str, JsonValue]], Field(max_length=20)]
    requested_tool_calls: Annotated[list[dict[str, JsonValue]], Field(max_length=20)]
    next_step_proposal: Annotated[int, Field(ge=1, le=7)] | None
    requires_confirmation: Annotated[bool, Field(strict=True)]


def _workflow_extraction(values: dict[str, JsonValue], step: int) -> DraftInput:
    def section(key):
        item = values.get(key, {})
        if not isinstance(item, dict):
            raise ValueError("invalid context section")
        return item

    def project(source, aliases):
        return {target: source[key] for key, target in aliases.items() if key in source}

    try:
        if step == 1:
            finance = section("finance") if "finance" in values else values
            result = project(finance, {"monthly_income_won": "monthly_income", "monthly_income": "monthly_income",
                                       "monthly_support_won": "monthly_support_won",
                                       "monthly_living_cost_won": "monthly_expenses_won",
                                       "monthly_expenses_won": "monthly_expenses_won",
                                       "monthly_target_savings_won": "savings_goal_won",
                                       "savings_goal_won": "savings_goal_won", "available_assets_won": "assets",
                                       "assets": "assets", "one_time_support_won": "one_time_support_won",
                                       "emergency_reserve_won": "emergency_reserve_won"})
        elif step == 2:
            housing = project(section("housing"), {"housing_types": "housing_types", "desired_rent_won": "rent_limit_won",
                              "rent_limit_won": "rent_limit_won", "max_deposit_won": "max_deposit", "max_deposit": "max_deposit",
                              "min_area_sqm": "min_area_m2", "max_area_sqm": "max_area_m2"})
            commute = section("commute") if "commute" in values else section("location")
            location = project(commute, {"destination_name": "destination_name", "max_commute_minutes": "max_commute_minutes",
                                         "destination": "destination"})
            if {"destination_latitude", "destination_longitude"} <= commute.keys():
                location["destination"] = {"latitude": commute["destination_latitude"], "longitude": commute["destination_longitude"]}
            result = {key: item for key, item in (("housing", housing), ("location", location)) if item}
        else:
            result = {}
        return DraftInput.model_validate(result)
    except (ValidationError, ValueError):
        raise ApiError(502, "INVALID_MODEL_RESPONSE", "추천 모델의 추출 항목을 확인할 수 없습니다.") from None


class RecommendationModelClient:
    """추천 Supervisor 호출을 담당한다."""

    def __init__(
        self,
        client: httpx.Client,
        endpoint: str,
        service_token: str,
        *,
        timeout_seconds: float = 15.0,
        contract_version: str = "legacy",
    ) -> None:
        self.contract_version = contract_version

        self._http = ModelHttpClient(
            client,
            endpoint,
            service_token,
            timeout_seconds=timeout_seconds,
        )

    def respond(
        self,
        payload: SupervisorRequest,
    ) -> SupervisorResponse:
        if self.contract_version == "3.0":
            return self._respond_to_workflow(payload)
        return self._http.post(
            payload,
            SupervisorResponse,
            exclude_unset=True,
        )

    def _respond_to_workflow(self, payload: SupervisorRequest) -> SupervisorResponse:
        workflow = payload.workflow_context or {"current_step": 1, "context_version": 1}
        context = workflow.get("user_context", {})
        result = self._http.post(
            WorkflowSupervisorRequest(user_message=payload.message.text, messages=payload.recent_messages,
                                      current_step=workflow["current_step"], user_context=context,
                                      context_version=workflow["context_version"],
                                      required_fields=workflow.get("required_fields", []),
                                      latest_tool_result=workflow.get("latest_tool_result")),
            WorkflowSupervisorResponse,
            contract_headers={"X-Contract-Version": "3.0"},
        )
        # Tool invocations and step proposals are advisory; the server builds the actionable state.
        return SupervisorResponse(
            intent="RECOMMENDATION", answer_status="OK", assistant_message=result.message,
            extracted_values=_workflow_extraction(result.extracted_values, workflow["current_step"]), field_states={},
            next_question_key=payload.current_question_key if result.missing_fields or result.requires_confirmation else None,
            target_question_key=None, handoff_target=None, legal_answer_status=None, tool_results=[],
        )
