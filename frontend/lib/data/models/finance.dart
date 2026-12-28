/// 생활비를 나눠 적는 항목. 빈칸은 0원이 아니라 아직 안 적은 항목이다.
const expenseItems = [
  '식비', '교통비', '통신비', '보험료', '관리비·공과금', '대출 월 납부액', '그 밖의 지출', //
];

/// 예산 칸 하나. 화면의 순서대로 적는다.
enum FinanceKey {
  income('월 실수령액', '예: 250'),
  savings('모은 돈', '예: 1,500'),
  expenses('독립 후 한 달 생활비 (월세 제외)', '예: 80'),
  savingGoal('매달 저축할 돈', '예: 50'),
  initialExtra('이사 등 초기 부대비 (예시)', '빈칸 가능'),
  reserve('남겨 둘 비상금', '빈칸 가능');

  const FinanceKey(this.label, this.hint);
  final String label;
  final String hint;
}

/// 예산 입력값(원). null은 "모름"이고 0과 다르다.
class FinanceInput {
  const FinanceInput([this.values = const {}, this.expenseByItem = const {}]);

  /// 초기 부대비 100만 원은 예시라서 고치거나 지울 수 있다.
  static const start = FinanceInput({FinanceKey.initialExtra: 1000000});

  final Map<FinanceKey, int> values;

  /// 항목별로 적은 생활비. 합계는 [FinanceKey.expenses]에 들어간다.
  final Map<String, int> expenseByItem;

  int? operator [](FinanceKey key) => values[key];

  FinanceInput withValue(FinanceKey key, int? won) => FinanceInput(
    {
      for (final entry in values.entries)
        if (entry.key != key) entry.key: entry.value,
      key: ?won,
    },
    // 합계를 직접 고치면 항목별 금액과 맞지 않으므로 비운다.
    key == FinanceKey.expenses ? const {} : expenseByItem,
  );

  FinanceInput withExpenseItem(String name, int? won) {
    final items = {
      for (final entry in expenseByItem.entries)
        if (entry.key != name) entry.key: entry.value,
      name: ?won,
    };
    final total = items.isEmpty ? null : items.values.reduce((a, b) => a + b);
    return FinanceInput(withValue(FinanceKey.expenses, total).values, items);
  }
}

/// 예산 계산 결과(원). 필요한 값이 하나라도 없으면 그 줄은 null이다.
class FinanceSummary {
  const FinanceSummary({
    this.remainingWon,
    this.afterSavingWon,
    this.preparationWon,
    this.shortageWon,
    this.maxRentWon,
    this.maxDepositWon,
    this.monthsToSave,
    this.cannotSave = false,
  });

  /// 한 달 남는 돈 = 수입 − 생활비 − 월세
  final int? remainingWon;

  /// 저축한 뒤 남는 돈
  final int? afterSavingWon;

  /// 독립 준비 금액 = 보증금 + 초기 부대비
  final int? preparationWon;

  /// 비상금까지 남기려면 부족한 돈. 충분하면 0.
  final int? shortageWon;

  /// 낼 수 있는 월세 = 수입 − 생활비 − 저축할 돈
  final int? maxRentWon;

  /// 마련할 수 있는 보증금 = 모은 돈 − 비상금 − 초기 부대비
  final int? maxDepositWon;

  /// 부족한 돈을 모으는 기간(개월, 올림).
  final int? monthsToSave;

  /// 부족한 돈이 있는데 저축할 돈이 0원이라 기간을 셀 수 없는 경우.
  final bool cannotSave;
}

enum RentLevel {
  /// 수입이나 지출을 다 듣지 못했다.
  unknown,

  /// 월세로 쓸 돈이 남지 않는다.
  none,

  /// 낼 수 있는 월세가 시세 가운데 값보다 적다.
  short,
  enough,
}

/// 낼 수 있는 월세와 비슷한 조건의 시세를 견준 결과.
/// 부족·충분 두 단계만 쓴다(12-26 결정). 나누는 기준은 서버가 정한다.
class RentPlan {
  const RentPlan({
    required this.level,
    required this.marketRentWon,
    this.maxRentWon,
  });

  /// 아직 계산하기 전이거나 서버가 답하지 못했을 때.
  static const unknown = RentPlan(level: RentLevel.unknown, marketRentWon: 0);

  final RentLevel level;
  final int marketRentWon;
  final int? maxRentWon;
}
