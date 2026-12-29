
from ...api.errors import ApiError
from .schemas import MAX_WON, Expense


# 생활비 합계 직접 입력을 구분하는 내부 저장 코드
DIRECT_TOTAL_CATEGORY = "TOTAL"


def validated_expense_total(expenses: list[Expense]) -> int:
    """세부 지출 항목의 중복 여부와 합계를 검증한다."""

    categories = {item.category for item in expenses}

    if len(categories) != len(expenses):
        raise ApiError(
            422,
            "DUPLICATE_EXPENSE",
            "같은 지출 항목은 한 번만 등록해 주세요.",
        )

    total_won = sum(
        item.monthly_amount for item in expenses
    )

    if total_won > MAX_WON:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "지출 합계가 저장 가능한 금액 범위를 초과했습니다.",
        )

    return total_won


def prepare_expense_records(
    expenses: list[Expense] | None,
    monthly_expenses_won: int | None,
) -> tuple[list[dict], int]:
    """입력 방식에 따라 저장할 지출 데이터와 합계를 반환한다."""

    # 합계 직접 입력
    if monthly_expenses_won is not None:
        if expenses:
            raise ApiError(
                422,
                "INVALID_INPUT",
                "생활비 합계와 세부 지출을 동시에 입력할 수 없습니다.",
            )

        records = [
            {
                "category": DIRECT_TOTAL_CATEGORY,
                "monthly_amount": monthly_expenses_won,
            }
        ]

        return records, monthly_expenses_won

    # 세부 항목 입력
    if expenses is None:
        raise ApiError(
            422,
            "INVALID_INPUT",
            "생활비 합계 또는 세부 지출을 입력해 주세요.",
        )

    total_won = validated_expense_total(expenses)

    records = [
        item.model_dump()
        for item in expenses
    ]

    return records, total_won


def get_direct_expense_total(
    records: list[dict],
) -> int | None:
    """저장된 데이터에서 직접 입력한 생활비 합계를 조회한다."""

    for record in records:
        if record["category"] == DIRECT_TOTAL_CATEGORY:
            return record["monthly_amount"]

    return None
