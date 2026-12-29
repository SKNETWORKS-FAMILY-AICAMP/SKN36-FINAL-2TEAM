import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../data/models/finance.dart';
import '../../data/repositories.dart';
import '../../widgets/formatters.dart';

/// 추천 챗봇이 하는 말. 상태를 바꾸지 않고 글자만 만든다.

const greeting =
    '안녕하세요! 첫 독립을 함께 준비할 추천 챗봇이에요. 먼저 부담 없는 월세를 계산하고, 원하는 집과 생활 방식을 들은 뒤 서울 동네 3곳을 찾아드릴게요. 한 번에 하나씩 여쭤볼게요. 답은 언제든 이전 질문으로 돌아가 바꿀 수 있고, 마지막에 한 번에 확인해요.';

/// 추천에 꼭 필요한 답을 비워 두면 언제 적는지 알려 준다. 꼭 필요하지 않으면 null이다.
String? requiredLater(AnswerKey? key) => switch (key) {
  AnswerKey.destination =>
    '괜찮아요. 출근하는 곳은 추천받을 때 꼭 필요해요. 정해지면 마지막 확인 카드에서 적어 주세요.',
  AnswerKey.income => '괜찮아요. 한 달 실수령액은 추천받을 때 꼭 필요해요. 마지막 확인 카드에서 적어 주세요.',
  AnswerKey.savingGoal =>
    '괜찮아요. 매달 저축할 돈은 추천받을 때 꼭 필요해요. 마지막 확인 카드에서 적어 주세요. 저축하지 않으면 0을 적으면 돼요.',
  _ => null,
};

/// 예산이 부족할 때 "집 조건 조정"과 "저축·지출 다시 보기"를 누르면 펼치는 답변.
enum RentMenu { home, money }

String plainQuestion(ChatQuestion question) => switch (question) {
  ChatQuestion.income => '한 달 실수령액은 어느 정도인가요?',
  ChatQuestion.expenses => '독립하면 한 달 생활비가 얼마나 들 것 같으세요? 월세와 저축은 빼고 식비, 교통비, 통신비, 보험료, 관리비를 어림잡아 더해 주세요.',
  ChatQuestion.saving => '매달 저축하는 금액이나 지키고 싶은 저축 목표가 있나요?',
  ChatQuestion.deposit => '보증금은 최대 얼마까지 가능하세요?',
  ChatQuestion.housing => '어떤 집을 찾으세요?',
  ChatQuestion.place => '주로 어디로 출퇴근하세요?',
  ChatQuestion.commute => '통근시간은 몇 분까지 괜찮으세요?',
  ChatQuestion.size => '원하는 집 크기도 있나요?',
  ChatQuestion.rent => '월세는 최대 얼마까지 생각하세요?',
  ChatQuestion.facilities => '이제 생활 이야기를 들려주세요. 집 근처에 꼭 있었으면 하는 곳이 있나요?',
  ChatQuestion.priority => '동네를 고를 때 무엇이 가장 중요하세요?',
};

String askText(ChatQuestion question, Answers answers, RentPlan plan) {
  final text = plainQuestion(question);
  final maxRent = plan.maxRentWon;
  final place = answers.destination;
  final minutes = answers.commuteMinutes;
  return switch (question) {
    ChatQuestion.deposit when maxRent == null =>
      '이제 어떤 집에서 살고 싶은지 알아볼까요? $text',
    ChatQuestion.deposit =>
      '수입과 지출, 저축 목표를 함께 보면 ${maxRentLine(maxRent!)} 이제 어떤 집에서 살고 싶은지 알아볼까요? $text',
    ChatQuestion.commute when place != null => '$place까지 통근시간은 몇 분까지 괜찮으세요?',
    ChatQuestion.place when place == null && minutes != null =>
      '통근시간은 ${minuteWords(minutes)}까지로 적어 둘게요. $text',
    ChatQuestion.rent => _askRent(answers, plan),
    _ => text,
  };
}

String maxRentLine(int won) => won > 0
    ? '월세는 ${formatManwon(won)} 안으로 잡는 것이 좋겠어요.'
    : '지금 저축 목표를 지키면 월세로 쓸 돈이 남지 않아요.';

String _askRent(Answers answers, RentPlan plan) {
  final rent = answers.rentWon;
  final kept = rent == null ? '' : ' 지금은 ${formatManwon(rent)}으로 적어 두었어요.';
  final near = '통근 ${answers.commuteMinutes}분 안의 동네';
  final market = switch (plan) {
    RentPlan(marketRentWon: final won?) =>
      '$near에서 비슷한 조건의 지난 월세 거래는 가운데 값이 ${formatManwon(won)}이에요.',
    RentPlan(noMarketReason: NoMarketReason.commuteUnknown) =>
      '출근하는 곳과 통근시간을 다 듣지 못해서 시세와 견주지 못했어요.',
    RentPlan(noMarketReason: NoMarketReason.fewTrades) =>
      '$near에는 비슷한 조건의 거래가 적어서 시세와 견주지 못했어요.',
    // 시세를 받지 못했으면 그 말만 뺀다.
    _ => '',
  };
  final maxRent = formatManwon(plan.maxRentWon);
  return switch (plan.level) {
    RentLevel.short =>
      '저축 목표를 지키면서 원하는 집을 구하기에는 예산이 조금 부족할 수 있어요. $market 낼 수 있는 월세는 $maxRent이고요.\n\n조건에 모두 맞는 집이 많지 않을 수 있는데, 어떤 방향으로 찾아볼까요?$kept',
    RentLevel.none =>
      '지금 수입과 지출, 저축 목표로는 월세로 쓸 돈이 남지 않아요. $market\n\n저축이나 지출을 다시 보거나, 생각하는 최대 월세를 말씀해 주세요.$kept',
    RentLevel.enough =>
      '원하는 집을 찾아볼 수 있는 예산이에요. $market\n\n계산으로는 월세 $maxRent까지 낼 수 있지만 다 쓸 필요는 없어요. 실제로 원하는 최대 월세는 어느 정도인가요?$kept',
    RentLevel.noMarket =>
      '계산으로는 월세 $maxRent까지 낼 수 있어요. $market\n\n다 쓸 필요는 없어요. 실제로 원하는 최대 월세는 어느 정도인가요?$kept',
    RentLevel.unknown =>
      '수입, 지출, 저축을 다 듣지 못해서 낼 수 있는 월세는 계산하지 못했어요. $market\n\n${plainQuestion(ChatQuestion.rent)}$kept',
  };
}

List<String> answerExamples(
  ChatQuestion question,
  RentPlan plan,
  RentMenu? menu,
) => switch (question) {
  ChatQuestion.income => const ['250만 원 정도예요', '300만 원 정도예요'],
  ChatQuestion.expenses => const ['60만 원 정도요', '80만 원 정도요'],
  ChatQuestion.saving => const ['매달 50만 원이요', '매달 80만 원이요', '저축은 안 해요'],
  ChatQuestion.deposit => const ['1,000만 원이요', '500만 원이요'],
  ChatQuestion.housing => const ['원룸이나 오피스텔이요', '빌라를 찾고 있어요', '아파트만 아니면 괜찮아요'],
  ChatQuestion.place => const ['강남역이요', '여의도역이요'],
  ChatQuestion.commute => const ['40분까지요', '30분까지요'],
  ChatQuestion.size => const ['크기는 상관없어요', '최소 6평이면 좋겠어요'],
  ChatQuestion.rent => _rentExamples(plan, menu),
  ChatQuestion.facilities => const ['헬스장이랑 마트요', '편의점과 카페요', '꼭 필요한 곳은 없어요'],
  ChatQuestion.priority => const ['출퇴근이 편한 거요', '주거비가 적게 드는 거요'],
};

List<String> _rentExamples(RentPlan plan, RentMenu? menu) {
  if (menu == RentMenu.home) {
    return const ['집 종류를 바꿀게요', '집 크기를 바꿀게요', '통근시간을 바꿀게요', '다른 방법을 고를게요'];
  }
  if (menu == RentMenu.money) {
    return const ['저축 목표를 바꿀게요', '지출을 바꿀게요', '다른 방법을 고를게요'];
  }
  final maxRent = plan.maxRentWon ?? 0;
  final maxText = formatManwon(maxRent);
  final market = plan.marketRentWon;
  if (market == null) {
    return switch (plan.level) {
      RentLevel.none => const ['저축이나 지출을 다시 볼게요'],
      RentLevel.noMarket => ['$maxText까지 괜찮아요'],
      _ => const ['60만 원이요', '50만 원이요'],
    };
  }
  final near = (market / 100000).round() * 100000;
  final nearText = formatManwon(near);
  return switch (plan.level) {
    RentLevel.short => const [
      '저렴한 동네 위주로 볼게요',
      '집 조건을 조정할게요',
      '저축이나 지출을 다시 볼게요',
    ],
    RentLevel.none => ['저축이나 지출을 다시 볼게요', '$nearText까지 생각해요'],
    RentLevel.unknown => [
      '$nearText이요',
      '${formatManwon(near > 100000 ? near - 100000 : 100000)}이요',
    ],
    RentLevel.enough when near < maxRent => [
      '$nearText이면 좋겠어요',
      '$maxText까지 괜찮아요',
    ],
    RentLevel.enough || RentLevel.noMarket => ['$maxText까지 괜찮아요'],
  };
}

/// "잘 모르겠어요" 자리에 보여 줄 말. null이면 건너뛰기 버튼을 두지 않는다.
String? skipLabel(ChatQuestion question) => switch (question) {
  ChatQuestion.place => '아직 정해지지 않았어요',
  ChatQuestion.income || ChatQuestion.saving => '나중에 적을게요',
  // "꼭 필요한 곳은 없어요"가 같은 일을 한다.
  ChatQuestion.facilities => null,
  _ => '잘 모르겠어요',
};

/// 못 알아들었을 때 한 번만 다시 묻는 말. null이면 다시 묻지 않는다.
String? retryHint(AnswerKey key) => switch (key) {
  AnswerKey.destination =>
    '어디인지 찾지 못했어요. 가까운 지하철역 이름으로 한 번만 다시 알려 주세요. 예: 여의도역',
  AnswerKey.commute => '몇 분인지 알아듣지 못했어요. 한 번만 다시 알려 주세요. 예: 40분',
  AnswerKey.income => '한 달에 실제로 받는 금액을 숫자로 한 번만 다시 알려 주세요. 예: 250만 원',
  AnswerKey.expenses => _moneyHint('80만 원'),
  AnswerKey.savingGoal => _moneyHint('50만 원'),
  AnswerKey.deposit => _moneyHint('1,000만 원'),
  AnswerKey.rent => _moneyHint('60만 원'),
  AnswerKey.size => '크기를 알아듣지 못했어요. 한 번만 다시 알려 주세요. 예: 6평 이상, 상관없어요',
  AnswerKey.housing || AnswerKey.facilities => null,
};

String _moneyHint(String example) =>
    '금액을 알아듣지 못했어요. 숫자로 한 번만 다시 알려 주세요. 예: $example';

/// 앞의 답을 다시 물을 때.
String askAgainText(ChatQuestion question, Answers answers, RentPlan plan) {
  final value = answerText(question, answers);
  if (value.isEmpty) {
    return '아직 답하지 않은 질문이에요. ${askText(question, answers, plan)}';
  }
  final again = switch (question) {
    ChatQuestion.housing => '어떤 집으로 바꿀까요?',
    ChatQuestion.place => '어디로 바꿀까요?',
    ChatQuestion.commute => '몇 분으로 바꿀까요?',
    ChatQuestion.size => '어떤 크기로 바꿀까요?',
    ChatQuestion.facilities => '어떤 곳으로 바꿀까요?',
    ChatQuestion.priority => '무엇으로 바꿀까요?',
    _ => '얼마로 바꿀까요?',
  };
  return value == _none
      ? '지금은 따로 없다고 하셨어요. $again'
      : '지금은 $value${endsWithConsonant(value) ? '이에요' : '예요'}. $again';
}

const _none = '따로 없어요';

/// 한 질문의 지금 답을 문장에 넣을 글자. 답이 없으면 빈 글자다.
String answerText(ChatQuestion question, Answers answers) => [
  for (final key in question.keys)
    if (answerWord(key, answers) case final word when word.isNotEmpty)
      key == AnswerKey.housing || key == AnswerKey.facilities
          ? word
          : '${key.label} $word',
].join(', ');

String answerWord(AnswerKey key, Answers answers) {
  if (key.finance case final financeKey?) {
    final won = answers.finance[financeKey];
    return won == null ? '' : formatManwon(won);
  }
  if (key.condition case final conditionKey?) {
    return answers.field(conditionKey).hasValue
        ? describeCondition(
            conditionKey,
            answers,
          ).replaceAll(' ($noDataLabel)', '')
        : '';
  }
  return switch (answers.size) {
    null => '',
    final size when size.isAny => '상관없음',
    final size => sizeText(size),
  };
}

/// 한 문장에 함께 말할 수 있는 칸까지 묶어, 바뀐 것을 견줄 때 쓴다.
Map<AnswerKey, String> answerWords(ChatQuestion question, Answers answers) => {
  for (final key in switch (question) {
    ChatQuestion.place ||
    ChatQuestion.commute => const [AnswerKey.destination, AnswerKey.commute],
    _ => question.keys,
  })
    key: answerWord(key, answers),
};

String changedText(
  ChatQuestion question,
  Map<AnswerKey, String> before,
  Answers answers,
) {
  final now = answerWords(question, answers);
  final lines = [
    for (final MapEntry(:key, value: word) in now.entries)
      if (word != before[key])
        switch (word) {
          '' => '${withObject(key.label)} 미확인으로 두었어요.',
          _none => '${withObject(key.label)} 따로 없는 것으로 바꿨어요.',
          _ => '${withObject(key.label)} ${withDirection(word)} 바꿨어요.',
        },
  ];
  if (lines.isNotEmpty) return lines.join(' ');
  final value = answerText(question, answers);
  return value.isEmpty || value == _none ? '그대로 둘게요.' : '$value 그대로 둘게요.';
}

const noDataLabel = '자료 부족';

/// 조건 한 칸을 화면에 보여 줄 글자.
String describeCondition(ConditionKey key, Answers answers) {
  final field = answers.field(key);
  final value = field.value;
  final minimum = answers.depositMinWon;
  return switch (value) {
    null =>
      field.deleted
          ? '지웠어요'
          : field.unknown
          ? '미확인'
          : '아직 비어 있어요',
    final int minutes when key == ConditionKey.commute => '$minutes분 이내',
    final int won when key == ConditionKey.deposit && minimum != null =>
      '${formatManwon(minimum)} ~ ${formatManwon(won)}',
    final int won => formatManwon(won),
    final List<String> names when names.isEmpty => _none,
    final List<String> names => [
      for (final name in names)
        name == facilityWithoutData ? '$name ($noDataLabel)' : name,
    ].join(', '),
    _ => '$value',
  };
}

String sizeText(SizeRange size) {
  String number(double value) =>
      value == value.roundToDouble() ? '${value.round()}' : '$value';
  return switch (size) {
    SizeRange(min: null, max: null) => '',
    SizeRange(min: null, :final max?) => '${number(max)}㎡ 이하',
    SizeRange(:final min?, max: null) => '${number(min)}㎡ 이상',
    SizeRange(:final min?, :final max?) => '${number(min)}~${number(max)}㎡',
  };
}

String minuteWords(int minutes) {
  if (minutes < 60) return '$minutes분';
  final rest = minutes % 60;
  return '${minutes ~/ 60}시간${rest == 0 ? '' : ' $rest분'}';
}
