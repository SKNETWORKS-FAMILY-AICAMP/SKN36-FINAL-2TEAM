import '../models/conditions.dart';
import '../models/recommendation.dart';
import '../repositories.dart';
import 'fake_place_repository.dart';

/// 한 문장에서 읽은 모든 결과.
class ParsedTalk {
  const ParsedTalk({
    this.values = const {},
    this.priorities = const [],
    this.lastPriority,
    this.priorityTie = false,
    this.prioritySwap,
    this.unsupportedFactors = const [],
    this.ambiguousAnswer = false,
    this.saidRoomByName = false,
  });

  final Map<AnswerKey, Object> values;
  final List<ScoreKind> priorities;
  final ScoreKind? lastPriority;
  final bool priorityTie;
  final (ScoreKind, ScoreKind)? prioritySwap;
  final List<String> unsupportedFactors;
  final bool ambiguousAnswer;
  final bool saidRoomByName;

  bool get hasAnyPriority =>
      priorities.isNotEmpty ||
      lastPriority != null ||
      priorityTie ||
      prioritySwap != null;
}

/// 말한 문장에서 여러 값을 한꺼번에 뽑는 규칙. 실제 서비스에서는 AI가 맡는다.
/// 잘 모르는 값은 추측하지 않고 비워 둔다.
ParsedTalk readTalk(
  String rawText,
  List<ChatQuestion> asked, {
  bool isChange = false,
}) {
  final unsupported = _readUnsupportedFactors(rawText);
  final text = _applySelfCorrections(rawText);
  final values = <AnswerKey, Object>{};

  // 1. 항목 이름이 붙은 금액(수입·생활비·저축·보증금·월세)과 '저축 안 함(0원)'.
  for (final (key, pattern, allowsZeroPhrase) in _moneyTopics) {
    final segment = _segmentAfter(text, pattern);
    if (segment == null) continue;
    if (key == AnswerKey.income && _annualSalary.hasMatch(segment)) continue;
    final money = readMoney(segment);
    if (money != null) {
      values[key] = money;
    } else if (allowsZeroPhrase &&
        _zeroPhrase.hasMatch(segment) &&
        !_undecided.hasMatch(segment)) {
      values[key] = 0;
    }
  }
  // '매달 50만 원 저축해요', '한 달에 250만 원 벌어요', '80만 원쯤 써요'처럼 숫자가 앞에 오는 말.
  for (final (key, beforeVerb) in _amountBeforeVerb) {
    if (values.containsKey(key)) continue;
    final match = beforeVerb.firstMatch(text);
    if (match == null) continue;
    if (key == AnswerKey.income && _annualSalary.hasMatch(match[0]!)) continue;
    final money = readMoney(match[1]!);
    if (money != null) values[key] = money;
  }

  // 2. '1000에 60 정도 생각해'처럼 보증금과 월세를 함께 부르는 말.
  if (!values.containsKey(AnswerKey.deposit) &&
      !values.containsKey(AnswerKey.rent)) {
    final pair = _depositRentPair.firstMatch(text);
    if (pair != null) {
      final deposit = readMoney(pair[2]!);
      final rent = readMoney(pair[3]!);
      if (deposit != null &&
          rent != null &&
          deposit >= 1000000 &&
          rent > 0 &&
          rent < deposit) {
        values[AnswerKey.deposit] = deposit;
        values[AnswerKey.rent] = rent;
      }
    }
  }

  // 3. 출근하는 곳과 희망 통근시간('역까지 걸어서 10분'은 통근시간으로 읽지 않는다).
  if (placeInSentence(text) case final place?) {
    values[AnswerKey.destination] = place;
  }
  final textWithoutWalk = text.replaceAll(_walkToStation, ' ');
  if (_readMinutes(textWithoutWalk) case final minutes?) {
    values[AnswerKey.commute] = minutes;
  }

  // 4. 집 종류, 크기, 필요한 시설.
  final housingAsked = asked.contains(ChatQuestion.housing);
  if (_readHousing(text, housingAsked: housingAsked) case final housing?) {
    values[AnswerKey.housing] = housing;
  }
  final sizeAskedAlone =
      asked.length == 1 && asked.single == ChatQuestion.size && !isChange;
  if (_readSize(text, sizeAskedAlone: sizeAskedAlone) case final size?) {
    values[AnswerKey.size] = size;
  }
  final facilitiesAsked = asked.contains(ChatQuestion.facilities);
  if (_readFacilities(text, facilitiesAsked: facilitiesAsked)
      case final facilities?) {
    values[AnswerKey.facilities] = facilities;
  }

  // 5. 우선순위(주거비·통근·생활).
  final priorityAsked = asked.contains(ChatQuestion.priority);
  final priority = _readPriority(text, priorityAsked: priorityAsked);

  // 6. 항목 이름 없이 숫자나 '없어요'만 답했을 때는 지금 물은 질문이 하나일 때만 넣는다.
  var ambiguous = false;
  if (values.isEmpty && !priority.hasAnyPriority && !isChange) {
    if (asked.length >= 2 && _digit.hasMatch(textWithoutWalk)) {
      ambiguous = true;
    } else if (asked.length == 1) {
      final single = _readSingleAsked(asked.single, textWithoutWalk);
      values.addAll(single);
    }
  }

  return ParsedTalk(
    values: values,
    priorities: priority.order,
    lastPriority: priority.last,
    priorityTie: priority.tie,
    prioritySwap: priority.swap,
    unsupportedFactors: unsupported,
    ambiguousAnswer: ambiguous,
    saidRoomByName:
        values.containsKey(AnswerKey.housing) && roomByName.hasMatch(text),
  );
}

/// 단일 질문 기준으로 값을 읽는다(기존 호출 호환용).
Map<AnswerKey, Object> readAnswer(ChatQuestion question, String text) =>
    readTalk(text, [question]).values;

final _digit = RegExp(r'\d');
final _annualSalary = RegExp(r'연봉|1년|일\s*년');
final _zeroPhrase = RegExp(
  r'(?:따로\s*)?(?:안\s*(?:해|하|모아|내)|못\s*(?:해|하|모아)|없(?:어|음|습|고|다|네|지)|0\s*원?)',
);

/// '아직 정한 게 없어요'는 0원이 아니라 모르는 값이다.
final _undecided = RegExp(
  r'(?:정한|정해진|정해\s*둔|생각한|생각해\s*본)\s*(?:게|건|것|적|금액)|못\s*정했',
);

final _moneyTopics = <(AnswerKey, RegExp, bool)>[
  (
    AnswerKey.income,
    RegExp(r'(?:한\s*달\s*)?(?:실수령(?:액)?|월급|수입|급여|버는\s*돈)'),
    false,
  ),
  (
    AnswerKey.expenses,
    RegExp(r'(?:독립\s*후\s*)?(?:한\s*달\s*)?(?:생활비|지출|쓰는\s*돈|나가는\s*돈)'),
    false,
  ),
  (
    AnswerKey.savingGoal,
    RegExp(r'(?:매달\s*)?(?:저축(?:\s*목표)?|적금|모으는\s*돈)'),
    true,
  ),
  (AnswerKey.deposit, RegExp(r'(?:최대\s*)?보증금'), true),
  (AnswerKey.rent, RegExp(r'(?:최대\s*)?월세'), false),
];

final _topicBoundary = RegExp(
  r'실수령|월급|수입|급여|생활비|지출|쓰는\s*돈|나가는\s*돈|저축|적금|보증금|월세|출근|통근|평수|면적|집\s*종류|첫째|둘째|셋째|1\s*순위|2\s*순위|3\s*순위|[.!?\n]',
);

final _amountBeforeVerb = <(AnswerKey, RegExp)>[
  (
    AnswerKey.savingGoal,
    RegExp(
      r'(\d[\d,.]*\s*(?:억|천|백)?[\d\s천백]*만?\s*원?)\s*(?:씩|정도|쯤)?\s*(?:저축|적금|모으|모아)',
    ),
  ),
  (
    AnswerKey.income,
    RegExp(
      r'(\d[\d,.]*\s*(?:억|천|백)?[\d\s천백]*만?\s*원?)\s*(?:정도|쯤)?\s*(?:벌어|벌고|받아|받고)',
    ),
  ),
  (
    AnswerKey.expenses,
    RegExp(
      r'(\d[\d,.]*\s*(?:억|천|백)?[\d\s천백]*만?\s*원?)\s*(?:정도|쯤)?\s*(?:써요|쓰고|나가)',
    ),
  ),
];

final _depositRentPair = RegExp(
  r'(^|[^가-힣\d])(\d[\d,.]*\s*(?:억|천|백)?[\d\s천백]*만?\s*원?)\s*에\s*(\d[\d,.]*\s*만?\s*원?)(?=\s|정도|쯤|선|까지|원|이요|요|생각|[.,!?]|$)',
);

final _walkToStation = RegExp(
  r'(?:지하철)?역(?:까지|에서)?\s*(?:걸어서|도보(?:로)?)\s*\d+\s*분|(?:걸어서|도보(?:로)?)\s*(?:지하철)?역(?:까지)?\s*\d+\s*분|역세권\s*(?:걸어서|도보)?\s*\d+\s*분|도보\s*\d+\s*분',
);

/// '월세 60, 아니 50으로 할게'처럼 같은 문장에서 고쳐 말한 앞 값을 지운다.
String _applySelfCorrections(String text) {
  var cleaned = text.replaceAll(
    RegExp(
      r'\d[\d,.]*\s*(?:억|천|백)?[\d\s천백]*만?\s*(?:원|분|평|㎡|m2)?'
      r'\s*[,./]?\s*(?:아니(?:고|라|야)?|말고)\s*(?=\d)',
    ),
    ' ',
  );
  final names = [for (final place in fakePlaces) place.name]
    ..sort((a, b) => b.length.compareTo(a.length));
  for (final name in names) {
    final short = name.endsWith('역')
        ? '${name.substring(0, name.length - 1)}역?'
        : RegExp.escape(name);
    cleaned = cleaned.replaceAll(
      RegExp('$short(?:은|는|이|가|으로|로)?\\s*(?:말고|,?\\s*아니(?:고|라)?)\\s*'),
      ' ',
    );
  }
  return cleaned;
}

List<String> _readUnsupportedFactors(String text) => [
  if (RegExp(r'공원|산책로|숲세권').hasMatch(text)) '공원',
  if (_walkToStation.hasMatch(text) ||
      RegExp(
        r'(?:지하철)?역(?:까지|에서)?\s*(?:걸어서|도보)|(?:걸어서|도보(?:로)?)\s*(?:지하철)?역|역세권\s*도보',
      ).hasMatch(text))
    '역까지 걸어서 몇 분인지',
];

String? _segmentAfter(String text, RegExp topic) {
  final match = topic.firstMatch(text);
  if (match == null) return null;
  final tail = text.substring(match.end);
  final stop = _topicBoundary.firstMatch(tail);
  return stop == null ? tail : tail.substring(0, stop.start);
}

Map<AnswerKey, Object> _readSingleAsked(ChatQuestion question, String text) {
  final none =
      !_digit.hasMatch(text) &&
      RegExp(r'(?:따로\s*)?(?:없(?:어|음|습|고|다|네|지)|안\s*(?:해|하|모아)|못\s*(?:해|하|모아))')
          .hasMatch(text);
  return switch (question) {
    ChatQuestion.income => {
      AnswerKey.income: ?_annualSalary.hasMatch(text) ? null : readMoney(text),
    },
    ChatQuestion.expenses => {AnswerKey.expenses: ?readMoney(text)},
    ChatQuestion.saving => {
      AnswerKey.savingGoal: ?(none ? 0 : readMoney(text)),
    },
    ChatQuestion.deposit => {AnswerKey.deposit: ?(none ? 0 : readMoney(text))},
    ChatQuestion.rent => {AnswerKey.rent: ?readMoney(text)},
    ChatQuestion.commute => {
      AnswerKey.commute: ?_readMinutes(text) ?? _readBareMinutes(text),
    },
    ChatQuestion.size => {
      AnswerKey.size: ?_readSize(text, sizeAskedAlone: true),
    },
    _ => const {},
  };
}

int? _readBareMinutes(String text) {
  final match = RegExp(r'^[^\d]*(\d{1,3})\s*(?:정도|쯤|이요|요)?[^\d]*$')
      .firstMatch(text);
  if (match == null) return null;
  final value = int.parse(match[1]!);
  return value > 0 && value <= 300 ? value : null;
}

/// 말로 적은 금액을 원으로 읽는다. '250만 원', '1억 2천만 원', '2,500,000원', '250'.
int? readMoney(String text) {
  // '10분', '6평', '20㎡', '1순위'처럼 돈이 아닌 숫자는 지우고 읽는다.
  final cleaned = text.replaceAll(
    RegExp(
      r'\d+(?:\.\d+)?\s*(?:분|시간|평|㎡|m2|제곱|순위|번째|곳|호선|번|살|세)',
      caseSensitive: false,
    ),
    ' ',
  );
  final source = cleaned.replaceAll(RegExp(r'[,\s]'), '');
  double size(String? word) => switch (word) {
    '천' => 1000,
    '백' => 100,
    _ => 1,
  };
  double? manwon;
  final big = RegExp(r'(\d+(?:\.\d+)?)억(?:(\d+(?:\.\d+)?)(천|백)?)?')
      .firstMatch(source);
  if (big != null) {
    final rest = big[2] == null ? 0 : double.parse(big[2]!) * size(big[3]);
    manwon = double.parse(big[1]!) * 10000 + rest;
  } else {
    final match = RegExp(r'(\d+(?:\.\d+)?)(천|백)?(?:(\d)백)?(만)?(원)?')
        .firstMatch(source);
    if (match == null) return null;
    manwon =
        double.parse(match[1]!) * size(match[2]) +
        (match[3] == null ? 0 : int.parse(match[3]!) * 100);
    // '만'을 붙이지 않은 큰 수는 원 단위로 적은 것으로 본다.
    if (match[4] == null &&
        (match[5] != null ? manwon >= 1000 : manwon >= 100000)) {
      manwon /= 10000;
    }
  }
  return manwon <= 10000000 ? (manwon * 10000).round() : null;
}

/// 크기는 평이나 ㎡로 말한다. '이하'라고 하지 않으면 가장 작은 크기로 본다.
SizeRange? _readSize(String text, {required bool sizeAskedAlone}) {
  final pattern = sizeAskedAlone
      ? RegExp(r'(\d+(?:\.\d+)?)\s*(평|㎡|m2|제곱(?:미터)?)?', caseSensitive: false)
      : RegExp(r'(\d+(?:\.\d+)?)\s*(평|㎡|m2|제곱(?:미터)?)', caseSensitive: false);
  final found = pattern.allMatches(text).toList();
  final rawUnit = found.map((m) => m[2]).nonNulls.lastOrNull ?? '평';
  final isPyeong = rawUnit == '평';
  final values = [
    for (final match in found)
      ((double.parse(match[1]!) *
                      (((match[2] ?? rawUnit) == '평' ||
                              isPyeong && match[2] == null)
                          ? squareMetersPerPyeong
                          : 1)) *
                  10)
              .round() /
          10,
  ].where((value) => value > 0 && value <= 300).toList()..sort();
  if (values.isEmpty) {
    final mentionsSize = sizeAskedAlone || RegExp(r'크기|평수|면적').hasMatch(text);
    return mentionsSize && RegExp(r'상관\s*없|아무|없어|괜찮|다\s*좋').hasMatch(text)
        ? SizeRange.any
        : null;
  }
  if (values.length > 1) return SizeRange(min: values.first, max: values.last);
  return RegExp(r'이하|미만|까지|넘지|작').hasMatch(text)
      ? SizeRange(max: values.single)
      : SizeRange(min: values.single);
}

int? _readMinutes(String text) {
  final hour = RegExp(r'(\d+)\s*시간(?:\s*(\d+)\s*분|\s*(반))?').firstMatch(text);
  final minutes = hour != null
      ? int.parse(hour[1]!) * 60 +
            (hour[3] != null ? 30 : int.parse(hour[2] ?? '0'))
      : int.parse(RegExp(r'(\d+)\s*분').firstMatch(text)?[1] ?? '0');
  return minutes > 0 && minutes <= 300 ? minutes : null;
}

/// 문장 속에서 목록에 있는 곳을 찾는다. '강남'처럼 역을 줄여 말해도 알아듣지만
/// 그 밖에는 짐작하지 않는다.
String? placeInSentence(String text) {
  final sentence = compactPlaceName(text);
  final names = [for (final place in fakePlaces) place.name]
    ..sort((a, b) => b.length.compareTo(a.length));
  for (final name in names) {
    if (sentence.contains(compactPlaceName(name))) return name;
  }
  for (final name in names.where((name) => name.endsWith('역'))) {
    final short = name.substring(0, name.length - 1);
    if (RegExp('$short(?=에|으로|로|쪽|근처|이요|요|이에요|예요|까지|[.,!?]|\$)')
        .hasMatch(sentence)) {
      return name;
    }
  }
  return null;
}

final roomByName = RegExp(r'원룸|투룸|자취방');

/// 원룸은 집 종류가 아니라 크기라서, 원룸이 많은 세 종류를 함께 고른다.
List<String>? _readHousing(String text, {required bool housingAsked}) {
  final patterns = {
    '오피스텔': RegExp(r'오피스텔|원룸|투룸|자취방'),
    '빌라': RegExp(r'빌라|연립|다세대|원룸|투룸|자취방'),
    '단독·다가구': RegExp(r'단독|다가구|원룸|투룸|자취방'),
    '아파트': RegExp(r'아파트'),
  };
  // '아파트만 아니면'처럼 말하면 그 종류를 빼고 나머지를 고른다.
  final denied = RegExp(
    r'(오피스텔|빌라|연립|다세대|단독|다가구|아파트)(?:만|은|는|이|가)?\s*(?:아니|빼|제외|말고|싫)',
  );
  final not = [for (final match in denied.allMatches(text)) match[0]!];
  final rest = text.replaceAll(denied, ' ');
  bool allowed(String name) => !not.any(patterns[name]!.hasMatch);
  final picked = housingOptions.where((name) => patterns[name]!.hasMatch(rest));
  final mentionsHousing =
      housingAsked || RegExp(r'집\s*종류|아무\s*집').hasMatch(rest);
  final any =
      mentionsHousing &&
      RegExp(r'상관\s*없|아무\s*(?:집|거)|다\s*(?:괜찮|좋)').hasMatch(rest);
  final chosen = any || (not.isNotEmpty && picked.isEmpty)
      ? housingOptions
      : picked;
  final result = chosen.where(allowed).toList();
  return result.isEmpty ? null : result;
}

List<String>? _readFacilities(String text, {required bool facilitiesAsked}) {
  // '강아지는 안 키워', '차는 없어'처럼 부정한 말은 필요한 시설로 넣지 않는다.
  final clauses = text.split(RegExp(r'[,.!?\n]|하지만|그런데'));
  final kept = [
    for (final clause in clauses)
      if (!RegExp(r'안\s*(?:키우|키워|가|다니|쓰)|없(?:어|음|고|습)').hasMatch(clause))
        clause,
  ].join(' ');
  final normalized = kept
      .replaceAll(RegExp(r'헬스장|요가|필라테스|수영장'), '운동시설')
      .replaceAll(RegExp(r'빨래방|세탁소'), '세탁')
      .replaceAll('독서실', '스터디카페');
  final found = [
    for (final name in facilityOptions)
      if (switch (name) {
        // '동물병원'을 병원으로, '스터디카페'를 카페로 세지 않는다.
        '병원' => normalized.replaceAll('동물병원', '').contains(name),
        '카페' => normalized.replaceAll('스터디카페', '').contains(name),
        _ => normalized.contains(name),
      })
        name,
  ];
  if (found.isNotEmpty) return found;
  return facilitiesAsked && RegExp(r'없(?:어|음|습|다|네|어요)|괜찮').hasMatch(text)
      ? const []
      : null;
}

// ------------------------------------------------------------ 우선순위 읽기 --

class _PriorityRead {
  const _PriorityRead({
    this.order = const [],
    this.last,
    this.tie = false,
    this.swap,
  });

  final List<ScoreKind> order;
  final ScoreKind? last;
  final bool tie;
  final (ScoreKind, ScoreKind)? swap;

  bool get hasAnyPriority =>
      order.isNotEmpty || last != null || tie || swap != null;
}

final _priorityWords = <ScoreKind, RegExp>{
  ScoreKind.housing: RegExp(r'주거비|주거|월세|보증금|집값|예산|비용|저렴|싼'),
  ScoreKind.commute: RegExp(r'통근|출퇴근|출근|교통|회사까지|역까지|걸어서'),
  ScoreKind.infrastructure: RegExp(
    r'인프라|생활시설|생활편의|생활(?!비)|시설|편의시설|편의점|헬스장|마트|카페|병원',
  ),
};

final _priorityCue = RegExp(
  r'순서|우선\s*순위|1\s*순위|2\s*순위|3\s*순위|첫\s*(?:째|번째)|둘\s*째|두\s*번째|셋\s*째|세\s*번째|'
  r'(?:제일|가장)\s*중요|(?:주거비?|통근|출퇴근|생활|인프라).{0,6}(?:상관\s*없|안\s*중요|덜\s*중요)|'
  r'(?:주거비?|통근|출퇴근|생활|인프라).{0,12}(?:바꿔|바꾸|변경)',
);

_PriorityRead _readPriority(String text, {required bool priorityAsked}) {
  if (!priorityAsked && !_priorityCue.hasMatch(text)) {
    return const _PriorityRead();
  }

  // 1. '통근이랑 주거 순서 바꿔 줘'
  if (RegExp(r'순서.{0,8}(?:바꿔|바꾸|변경|뒤집)|(?:이랑|랑|과|와).{0,12}(?:바꿔|바꾸|변경)')
      .hasMatch(text)) {
    final mentioned = _kindsInOrder(text);
    if (mentioned.length == 2) {
      return _PriorityRead(swap: (mentioned[0], mentioned[1]));
    }
  }

  // 2. '주거비는 상관없어' → 3순위
  ScoreKind? last;
  final dontCare = RegExp(
    r'(주거비|주거|월세|예산|통근|출퇴근|생활시설|생활|인프라)(?:은|는|이|가)?\s*'
    r'(?:상관\s*없|안\s*중요|덜\s*중요|마지막|꼴찌|3\s*순위)',
  ).firstMatch(text);
  if (dontCare != null) {
    last = _kindOf(dontCare[1]!);
  }

  // 3. '둘 다 중요해', '다 똑같아'
  if (RegExp(
    r'둘\s*다\s*(?:중요|비슷|같|좋)|(?:세\s*개|셋|전부|모두|다)\s*(?:똑같|비슷|중요|같)|'
    r'순서(?:를|가)?\s*(?:못|안|어렵|모르)|우열|고르기\s*어렵',
  ).hasMatch(text)) {
    return _PriorityRead(order: _kindsInOrder(text), last: last, tie: true);
  }

  // 4. '첫째는 ..., 둘째는 ..., 셋째는 ...' / '1순위는 ...'
  final ordinals = [
    RegExp(r'첫\s*(?:째|번째)|1\s*순위|일\s*순위'),
    RegExp(r'둘\s*째|두\s*번째|2\s*순위|이\s*순위'),
    RegExp(r'셋\s*째|세\s*번째|3\s*순위|삼\s*순위'),
  ];
  final hits = <(int, int)>[
    for (final (rank, pattern) in ordinals.indexed)
      if (pattern.firstMatch(text) case final m?) (rank, m.start),
  ]..sort((a, b) => a.$2.compareTo(b.$2));
  if (hits.isNotEmpty) {
    final ordered = <ScoreKind>[];
    for (var i = 0; i < hits.length; i++) {
      final start = hits[i].$2;
      final end = i + 1 < hits.length ? hits[i + 1].$2 : text.length;
      final slice = text.substring(start, end);
      final found = _kindsInOrder(slice);
      for (final kind in found) {
        if (!ordered.contains(kind)) {
          ordered.add(kind);
          break;
        }
      }
    }
    if (ordered.isNotEmpty) {
      return _PriorityRead(order: ordered, last: last);
    }
  }

  // 5. '순서대로 주거, 통근, 인프라야' 또는 우선순위 질문에 바로 답한 경우
  var rest = dontCare == null
      ? text
      : text.replaceRange(dontCare.start, dontCare.end, ' ');
  if (!priorityAsked) {
    // 다른 조건 값('월세 60', '보증금 1000', '강남역 출근', '통근 40분')이 순위로 읽히지 않게 뺀다.
    rest = rest
        .replaceAll(
          RegExp(
            r'(?:월세|보증금|예산|통근(?:\s*시간)?)(?:은|는|이|가|로|으로)?\s*\d[\d,.\s억천백만원분시간]*',
          ),
          ' ',
        )
        .replaceAll(RegExp(r'[가-힣\d]+역(?:으로|로|에|까지)?\s*출근'), ' ');
  }
  // '생활보다 주거비'처럼 비교해 말하면 뒤에 온 항목을 앞순위로 둔다.
  final compare = RegExp(
    r'(주거비|주거|월세|예산|통근|출퇴근|생활시설|생활(?!비)|인프라)\s*보다(?:는)?\s*'
    r'(주거비|주거|월세|예산|통근|출퇴근|생활시설|생활(?!비)|인프라)',
  ).firstMatch(rest);
  if (compare != null) {
    final lower = _kindOf(compare[1]!);
    final higher = _kindOf(compare[2]!);
    if (higher != null && lower != null && higher != lower) {
      return _PriorityRead(
        order: [higher, if (lower != last) lower],
        last: last,
      );
    }
  }
  final mentioned = [
    for (final kind in _kindsInOrder(rest))
      if (kind != last) kind,
  ];
  return _PriorityRead(order: mentioned, last: last);
}

ScoreKind? _kindOf(String word) {
  for (final MapEntry(key: kind, value: pattern) in _priorityWords.entries) {
    if (pattern.hasMatch(word)) return kind;
  }
  return null;
}

List<ScoreKind> _kindsInOrder(String text) {
  final matches = <(int, ScoreKind)>[
    for (final MapEntry(key: kind, value: pattern) in _priorityWords.entries)
      if (pattern.firstMatch(text) case final m?) (m.start, kind),
  ]..sort((a, b) => a.$1.compareTo(b.$1));
  return [for (final (_, kind) in matches) kind];
}

const _counts = {
  '한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, //
  '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '열두': 12, '열다섯': 15, '스무': 20,
};
const _digits = {
  '일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, //
  '육': 6, '칠': 7, '팔': 8, '구': 9,
};
const _units = {'십': 10, '백': 100, '천': 1000};

/// '한 시간 반', '사십 분', '이백오십만', '천만 원'처럼 우리말로 적은 숫자를 바꾼다.
String digitWords(String text) {
  int number(String word) {
    var sum = 0;
    var now = 0;
    for (final letter in word.split('')) {
      if (_digits[letter] case final digit?) {
        now = digit;
      } else {
        sum += (now == 0 ? 1 : now) * _units[letter]!;
        now = 0;
      }
    }
    return sum + now;
  }

  final words = _counts.keys.toList()
    ..sort((a, b) => b.length.compareTo(a.length));
  return text
      .replaceAllMapped(
        RegExp('(^|[^가-힣]|역|까지)(${words.join('|')})\\s*(시간|평)'),
        (m) {
          final space = RegExp('[가-힣]').hasMatch(m[1]!) ? ' ' : '';
          return '${m[1]}$space${_counts[m[2]]}${m[3]}';
        },
      )
      .replaceAllMapped(RegExp(r'(^|[^가-힣])반\s*시간'), (m) => '${m[1]} 30분')
      .replaceAllMapped(
        RegExp(r'([일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?)\s*(분|평)'),
        (m) => '${number(m[1]!)}${m[2]}',
      )
      .replaceAllMapped(
        RegExp(
          r'(^|[^가-힣\d]|은|는|이|가|을|를|로|으로|도)([일이삼사오육칠팔구십백천]*[십백천][일이삼사오육칠팔구십백천]*)\s*만',
        ),
        (m) => '${m[1]}${number(m[2]!)}만',
      );
}
