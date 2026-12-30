import '../models/life_type.dart';

/// 말한 선호에서만 단일 생활유형과 근거를 찾는 규칙. 실제로는 AI가 맡는다.
/// 수입·직업·나이로 성향을 짐작하지 않고, 부정한 말('강아지는 안 키워')은 근거에서 뺀다.
LifeReading readLife(List<LifeSource> sources) {
  final scored = <_ScoredType>[];
  for (final MapEntry(key: type, value: pattern) in _patterns.entries) {
    final evidence = <LifeEvidence>[];
    var strength = 0;
    var hasStrongEmphasis = false;
    var lastSourceIndex = -1;
    var lastMatchPosition = -1;

    for (final (sourceIndex, source) in sources.indexed) {
      if (_allowed[source.kind]?.contains(type) == false) continue;
      final scan = _scan(source.text, pattern);
      // 나중에 분명히 부정한 선호는 예전 말로 되살리지 않는다.
      if (scan.denied && scan.positive.isEmpty) {
        strength = 0;
        hasStrongEmphasis = false;
        evidence.clear();
      } else if (scan.positive.isNotEmpty) {
        strength += scan.positive.length * _weight(source);
        if (scan.emphasized) hasStrongEmphasis = true;
        lastSourceIndex = sourceIndex;
        lastMatchPosition = scan.lastOffset;
        evidence.add(LifeEvidence(source, scan.positive));
      }
    }
    if (strength > 0) {
      scored.add(
        _ScoredType(
          type: type,
          evidence: evidence,
          strength: strength,
          emphasized: hasStrongEmphasis,
          lastSourceIndex: lastSourceIndex,
          lastMatchPosition: lastMatchPosition,
        ),
      );
    }
  }

  if (scored.isEmpty) return const LifeReading();

  // '다 주세요 인간'은 골고루 원한다고 직접 말했을 때만 고른다.
  final balanced = scored
      .where((item) => item.type == LifeType.balanced)
      .firstOrNull;
  if (balanced != null) {
    return LifeReading(type: LifeType.balanced, evidence: balanced.evidence);
  }

  final rest = scored.where((item) => item.type != LifeType.balanced).toList();
  if (rest.isEmpty) return const LifeReading();

  final maxStrength = rest
      .map((item) => item.strength)
      .reduce((a, b) => a > b ? a : b);
  // 근거 세기가 비슷한 후보(최고 점수의 75% 이상)끼리는
  // '가장·제일' 강조가 붙은 말 → 더 나중에 한 말 순서로 하나를 정한다.
  final contenders =
      rest.where((item) => item.strength >= maxStrength * 0.75).toList()
        ..sort((a, b) {
          if (a.emphasized != b.emphasized) return a.emphasized ? -1 : 1;
          final bySource = b.lastSourceIndex.compareTo(a.lastSourceIndex);
          if (bySource != 0) return bySource;
          final byPos = b.lastMatchPosition.compareTo(a.lastMatchPosition);
          if (byPos != 0) return byPos;
          return b.strength.compareTo(a.strength);
        });

  final winner = contenders.first;
  return LifeReading(type: winner.type, evidence: winner.evidence);
}

class _ScoredType {
  const _ScoredType({
    required this.type,
    required this.evidence,
    required this.strength,
    required this.emphasized,
    required this.lastSourceIndex,
    required this.lastMatchPosition,
  });

  final LifeType type;
  final List<LifeEvidence> evidence;
  final int strength;
  final bool emphasized;
  final int lastSourceIndex;
  final int lastMatchPosition;
}

final _patterns = {
  LifeType.growth: RegExp(r'스터디카페|공부|자격증|자기계발|서점|독서|학원'),
  LifeType.health: RegExp(r'헬스장|운동시설|필라테스|요가|수영|병원|약국|건강|운동'),
  LifeType.convenience: RegExp(r'마트|편의점|세탁|빨래방|장보기|생활편의|살림'),
  LifeType.leisure: RegExp(r'쇼핑|오락시설|노래방|PC방|피시방|게임|취미|여가|문화생활'),
  LifeType.food: RegExp(r'음식점|맛집|카페|외식|커피|디저트'),
  LifeType.pet: RegExp(r'반려동물|반려견|반려묘|강아지|고양이|동물병원'),
  LifeType.vehicle: RegExp(r'자가용|자차|자동차|운전|드라이브|주유소|주차'),
  LifeType.balanced: RegExp(
    r'골고루|두루두루|생활.{0,6}균형|시설.{0,6}균형|모두.{0,8}중요|다.{0,6}포기.{0,4}못|균형있게.{0,6}(?:생활|살)',
  ),
  LifeType.home: RegExp(
    r'집콕|집순이|집돌이|재택|집에서.{0,10}(?:쉬|보내)|집에있는.{0,8}(?:좋|편)|집중심|외출.{0,5}(?:적|안|싫)',
  ),
  LifeType.rest: RegExp(
    r'느긋|최소한.{0,8}(?:시설|편의)|기본.{0,6}(?:시설|편의).{0,6}만|시설.{0,8}많.{0,8}필요.{0,4}없|한적하게.{0,6}쉬|아무것도.{0,8}안하고싶|최소소비',
  ),
};
final _anyKeyword = RegExp(
  _patterns.values.map((pattern) => pattern.pattern).join('|'),
);

/// 출근이나 집 이야기에서는 관련 있는 유형만 읽는다.
const _allowed = {
  LifeSourceKind.destination: [LifeType.vehicle],
  LifeSourceKind.commute: [LifeType.vehicle],
  LifeSourceKind.housing: [
    LifeType.pet,
    LifeType.vehicle,
    LifeType.home,
    LifeType.rest,
  ],
};

int _weight(LifeSource source) => switch (source.kind) {
  LifeSourceKind.facilities => 2,
  LifeSourceKind.priority => 3,
  LifeSourceKind.note => 3,
  _ => 1,
};

final _denied = RegExp(
  r'^.{0,6}(?:말고|빼고|제외|없이|보다|보단|(?:안|못)(?:키우|키워|가|다니|이용|해|하|먹|마시|쓰|챙기)|없|필요.{0,3}없|싫)',
);

final _strongCue = RegExp(r'가장|제일');

({List<String> positive, bool denied, bool emphasized, int lastOffset}) _scan(
  String text,
  RegExp pattern,
) {
  final compact = text.replaceAll(RegExp(r'\s+'), '');
  final positive = <String>{};
  var denied = false;
  var emphasized = false;
  var lastOffset = -1;
  for (final match in pattern.allMatches(compact)) {
    final word = match[0]!;
    final before = compact.substring(0, match.start);
    // '스터디카페'를 카페 탐방으로, '동물병원'을 본인의 건강 선호로 세지 않는다.
    if (word == '카페' && before.endsWith('스터디')) continue;
    if (word == '병원' && before.endsWith('동물')) continue;
    if (word == '마트' && before.endsWith('스')) continue;
    var after = compact.substring(match.end);
    if (after.length > 20) after = after.substring(0, 20);
    after = after.split(RegExp(r'[,.!?。\n]|하지만|그런데|대신')).first;
    final next = _anyKeyword.firstMatch(after);
    if (next != null) after = after.substring(0, next.start);
    if (_denied.hasMatch(after)) {
      denied = true;
    } else {
      positive.add(word);
      lastOffset = match.start;
      final nearBefore = before.length > 10
          ? before.substring(before.length - 10)
          : before;
      if (_strongCue.hasMatch(nearBefore) || _strongCue.hasMatch(after)) {
        emphasized = true;
      }
    }
  }
  return (
    positive: positive.take(2).toList(),
    denied: denied,
    emphasized: emphasized,
    lastOffset: lastOffset,
  );
}
