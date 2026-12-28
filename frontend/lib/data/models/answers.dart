import 'conditions.dart';
import 'finance.dart';
import 'life_type.dart';
import 'recommendation.dart';

/// 추천받기 전에 사용자가 정한 모든 값. 확인 카드가 이 값을 고친다.
///
/// 지난 추천으로 되돌리거나 고치기를 취소할 때는 [copy]로 떠 둔 것을 쓴다.
class Answers {
  Answers()
    : conditions = {
        for (final key in ConditionKey.values) key: const ConditionField(),
      };

  Answers._(this.conditions);

  final Map<ConditionKey, ConditionField> conditions;

  /// null이면 아직 듣지 못한 것이고, [SizeRange.any]면 크기를 가리지 않는다.
  SizeRange? size;
  int? depositMinWon;
  String? priority;

  /// '저렴한 동네 위주로 볼게요'를 골랐는지. 직접 월세를 정하면 풀린다.
  bool saveMode = false;
  FinanceInput finance = FinanceInput.start;
  Weights weights = Weights.standard;

  /// 사용자가 확인한 생활유형과 직접 고친 생활 분류의 단계.
  LifeType? lifeType;
  Map<String, LifeLevel> lifeLevels = {};

  Answers copy() => Answers._(Map.of(conditions))
    ..size = size
    ..depositMinWon = depositMinWon
    ..priority = priority
    ..saveMode = saveMode
    ..finance = finance
    ..weights = weights
    ..lifeType = lifeType
    ..lifeLevels = Map.of(lifeLevels);

  ConditionField field(ConditionKey key) => conditions[key]!;
  String? get destination => field(ConditionKey.destination).value as String?;
  int? get commuteMinutes => field(ConditionKey.commute).value as int?;
  int? get depositWon => field(ConditionKey.deposit).value as int?;
  int? get rentWon => field(ConditionKey.rent).value as int?;
  List<String> get housing => _names(ConditionKey.housing);
  List<String> get facilities => _names(ConditionKey.facilities);
  List<String> get districts => _names(ConditionKey.area);
  bool get hasSize => !(size?.isAny ?? true);
  bool get hasAnyCondition => conditions.values.any((field) => field.hasValue);

  List<String> _names(ConditionKey key) =>
      (field(key).value as List<String>?) ?? const [];

  /// 직접 고친 단계가 먼저다. 나머지는 고른 시설과 생활유형의 분류가 중요, 그 밖은 보통이다.
  LifeLevel lifeLevelOf(String group) =>
      lifeLevels[group] ??
      ((lifeType?.groups.contains(group) ?? false) ||
              facilityGroups[group]!.any(facilities.contains)
          ? LifeLevel.high
          : LifeLevel.normal);

  Map<String, LifeLevel> get allLifeLevels => {
    for (final group in facilityGroups.keys) group: lifeLevelOf(group),
  };

  List<String> groupsAt(LifeLevel level) => [
    for (final group in facilityGroups.keys)
      if (lifeLevelOf(group) == level) group,
  ];

  /// 생활유형 때문에 지금 '중요해요'로 맞춰진 분류.
  List<String> get typeGroupsInUse => [
    for (final group in lifeType?.groups ?? const <String>[])
      if (lifeLevelOf(group) == LifeLevel.high) group,
  ];

  RecommendRequest get request => RecommendRequest(
    destination: destination,
    commuteLimitMinutes: commuteMinutes,
    depositMinWon: depositMinWon,
    depositMaxWon: depositWon,
    rentMaxWon: rentWon,
    housingTypes: housing,
    size: size ?? SizeRange.any,
    facilities: facilities,
    ageBand: field(ConditionKey.age).value as String?,
    preferredDistricts: districts,
    lifeLevels: allLifeLevels,
  );
}

/// 회원이 지난번 추천에 쓴 비중.
class WeightSettings {
  WeightSettings.of(Answers answers)
    : priority = answers.priority,
      weights = answers.weights,
      lifeLevels = Map.of(answers.lifeLevels);

  const WeightSettings({
    required this.priority,
    required this.weights,
    required this.lifeLevels,
  });

  final String? priority;
  final Weights weights;
  final Map<String, LifeLevel> lifeLevels;

  void applyTo(Answers answers) {
    answers
      ..priority = priority
      ..weights = weights
      ..lifeLevels = Map.of(lifeLevels);
  }

  bool isUsedBy(Answers answers) =>
      answers.weights == weights &&
      facilityGroups.keys.every(
        (group) => answers.lifeLevels[group] == lifeLevels[group],
      );
}

/// 회원의 최근 추천 한 건. 추천받을 때의 조건과 결과를 함께 둔다.
class PastRecommendation {
  const PastRecommendation({
    required this.id,
    required this.madeAt,
    required this.answers,
    required this.result,
    required this.shown,
    this.onlyEligible = false,
    this.isPinned = false,
    this.isExample = false,
  });

  final String id;
  final DateTime madeAt;
  final Answers answers;
  final RecommendationResult result;

  /// 추천받을 때 화면에 보인 세 곳.
  final List<RecommendedRegion> shown;
  final bool onlyEligible;
  final bool isPinned;

  /// 목업에서 옮긴 예시인지.
  final bool isExample;

  String get title => shown.length > 1
      ? '${shown.first.name} 외 ${shown.length - 1}곳'
      : shown.first.name;

  PastRecommendation withPin(bool pinned) => PastRecommendation(
    id: id,
    madeAt: madeAt,
    answers: answers,
    result: result,
    shown: shown,
    onlyEligible: onlyEligible,
    isPinned: pinned,
    isExample: isExample,
  );
}

/// 가상 인물의 추천. 추천을 받기 전에 지역 분석이 어떻게 보이는지 알려 준다.
class ExampleRecommendation {
  const ExampleRecommendation({
    required this.name,
    required this.title,
    required this.description,
    required this.item,
  });

  final String name;
  final String title;
  final String description;
  final PastRecommendation item;
}
