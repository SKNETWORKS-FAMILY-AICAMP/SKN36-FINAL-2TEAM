from enum import StrEnum


class ToolStatus(StrEnum):
    """공통 Tool 실행 상태."""

    OK = "OK"
    PARTIAL = "PARTIAL"
    NO_DATA = "NO_DATA"
    NEEDS_INPUT = "NEEDS_INPUT"
    REJECTED = "REJECTED"
    ERROR = "ERROR"


class BudgetStatus(StrEnum):
    """개인 주거 예산 분석 상태."""

    SUFFICIENT = "SUFFICIENT"
    INSUFFICIENT = "INSUFFICIENT"
    NO_AVAILABLE_BUDGET = "NO_AVAILABLE_BUDGET"


class MarketComparisonStatus(StrEnum):
    """개인 예산과 실제 거래 시장 비교 상태."""

    SHORT = "SHORT"
    SUFFICIENT = "SUFFICIENT"


class IndependencePlanStatus(StrEnum):
    """독립 준비 계획 상태."""

    READY = "READY"
    PREPARATION_REQUIRED = "PREPARATION_REQUIRED"
    NOT_FEASIBLE = "NOT_FEASIBLE"
    NEEDS_INPUT = "NEEDS_INPUT"


class PriorityDimension(StrEnum):
    """주거지 선택 상위 우선순위."""

    HOUSING = "housing"
    COMMUTE = "commute"
    LIFE = "life"


class AmenityGroup(StrEnum):
    """생활 인프라 7개 그룹."""

    EDUCATION = "education"
    HEALTH = "health"
    CONVENIENCE = "convenience"
    LEISURE = "leisure"
    FOOD = "food"
    PET = "pet"
    VEHICLE = "vehicle"


class LifestyleType(StrEnum):
    """라이프스타일 10개 유형."""

    GROWTH = "growth"
    HEALTH = "health"
    CONVENIENCE = "convenience"
    LEISURE = "leisure"
    FOOD = "food"
    PET = "pet"
    VEHICLE = "vehicle"
    BALANCED = "balanced"
    HOME = "home"
    REST = "rest"