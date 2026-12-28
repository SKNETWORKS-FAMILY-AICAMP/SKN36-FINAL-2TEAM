import '../models/life_type.dart';

/// 말한 선호에서만 생활유형의 근거를 찾는 간단한 규칙. 실제로는 AI가 맡는다.
/// 나이나 소득으로 성향을 짐작하지 않는다.
LifeReading readLife(List<LifeSource> sources) {
  final found = <(LifeCandidate, int)>[];
  for (final MapEntry(key: type, value: pattern) in _patterns.entries) {
    final evidence = <LifeEvidence>[];
    var strength = 0;
    for (final source in sources) {
      if (_allowed[source.kind]?.contains(type) == false) continue;
      final (positive, denied) = _scan(source.text, type, pattern);
      // 나중에 분명히 부정한 선호는 예전 말로 되살리지 않는다.
      if (denied && positive.isEmpty) {
        strength = 0;
        evidence.clear();
      } else if (positive.isNotEmpty) {
        strength += positive.length * _weight(source);
        evidence.add(LifeEvidence(source, positive));
      }
    }
    if (strength > 0) found.add((LifeCandidate(type, evidence), strength));
  }
  final order = {for (final (index, item) in found.indexed) item: index};
  found.sort((a, b) {
    final byStrength = b.$2.compareTo(a.$2);
    return byStrength != 0 ? byStrength : order[a]!.compareTo(order[b]!);
  });
  // 균형형은 직접 말했을 때만 후보가 되고, 그때는 먼저 제안한다.
  final balanced = found
      .where((item) => item.$1.type == LifeType.balanced)
      .firstOrNull;
  final isMixed =
      balanced == null &&
      found.length > 1 &&
      found[1].$2 >= found.first.$2 * .75;
  return LifeReading(
    suggested: isMixed ? null : (balanced ?? found.firstOrNull)?.$1.type,
    candidates: [for (final item in found.take(3)) item.$1],
  );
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
  LifeSourceKind.note =>
    RegExp(r'가장|제일|더\s?중요|보다는|대신|말고').hasMatch(source.text) ? 9 : 3,
  _ => 1,
};

final _denied = RegExp(
  r'^.{0,6}(?:말고|빼고|제외|없이|보다|보단|(?:안|못)(?:키우|키워|가|다니|이용|해|하|먹|마시|쓰|챙기)|없|필요.{0,3}없|싫)',
);

(List<String>, bool) _scan(String text, LifeType type, RegExp pattern) {
  final compact = text.replaceAll(RegExp(r'\s+'), '');
  final positive = <String>{};
  var denied = false;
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
    }
  }
  // 같은 말을 되풀이했다고 확신이 커지지 않도록 두 개까지만 센다.
  return (positive.take(2).toList(), denied);
}
