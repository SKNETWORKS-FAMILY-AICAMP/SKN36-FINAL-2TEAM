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

  /// 사용자가 정한 주거비·통근·생활의 순서(겹치지 않음). 세 개가 모두 차야 확정된 순서다.
  List<ScoreKind> priorities = const [];

  /// '저렴한 동네 위주로 볼게요'를 골랐는지. 직접 월세를 정하면 풀린다.
  bool saveMode = false;
  FinanceInput finance = FinanceInput.start;
  Weights weights = Weights.standard;

  /// 사용자가 확인한 생활유형. '필요한 시설'은 유형 분류 근거로만 쓰고 점수는 이 유형 표를 따른다.
  LifeType? lifeType;

  bool get hasPriorities => priorities.length == ScoreKind.values.length;

  /// 화면에서 순서 세 줄을 보여 줄 때 쓰는 값. 아직 정하지 않았으면 기본 순서로 보여 준다.
  List<ScoreKind> get effectivePriorities => [
    ...priorities,
    for (final kind in defaultPriorityOrder)
      if (!priorities.contains(kind)) kind,
  ];

  void setPriorities(List<ScoreKind> next) {
    final distinct = <ScoreKind>[];
    for (final kind in next) {
      if (!distinct.contains(kind)) distinct.add(kind);
    }
    priorities = List.unmodifiable(distinct);
    if (distinct.length == ScoreKind.values.length) {
      weights = Weights.fromPriorities(distinct);
    }
  }

  Answers copy() => Answers._(Map.of(conditions))
    ..size = size
    ..depositMinWon = depositMinWon
    ..priorities = List.unmodifiable(priorities)
    ..saveMode = saveMode
    ..finance = finance
    ..weights = weights
    ..lifeType = lifeType;

  ConditionField field(ConditionKey key) => conditions[key]!;
  String? get destination => field(ConditionKey.destination).value as String?;
  int? get commuteMinutes => field(ConditionKey.commute).value as int?;
  int? get depositWon => field(ConditionKey.deposit).value as int?;
  int? get rentWon => field(ConditionKey.rent).value as int?;
  List<String> get housing => _names(ConditionKey.housing);
  List<String> get facilities => _names(ConditionKey.facilities);
  List<String> get districts => _names(ConditionKey.area);
  bool get hasSize => !(size?.isAny ?? true);
  bool get hasAnyCondition =>
      conditions.values.any((field) => field.hasValue) ||
      finance != FinanceInput.start ||
      priorities.isNotEmpty ||
      lifeType != null;

  List<String> _names(ConditionKey key) =>
      (field(key).value as List<String>?) ?? const [];

  /// 확인한 생활유형에서 비중이 30% 이상인 분류.
  List<String> get emphasizedGroups => lifeType?.emphasizedGroups ?? const [];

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
    facilityWeights: (lifeType ?? LifeType.balanced).facilityWeights,
  );
}

/// 회원이 지난번 추천에 쓴 우선순위 순서.
class WeightSettings {
  WeightSettings.of(Answers answers)
    : priorities = List.unmodifiable(answers.effectivePriorities),
      weights = Weights.fromPriorities(answers.effectivePriorities);

  const WeightSettings({required this.priorities, required this.weights});

  final List<ScoreKind> priorities;
  final Weights weights;

  void applyTo(Answers answers) {
    answers
      ..setPriorities(priorities)
      ..weights = weights;
  }

  bool isUsedBy(Answers answers) {
    final current = answers.effectivePriorities;
    if (current.length != priorities.length) return false;
    for (var i = 0; i < priorities.length; i++) {
      if (current[i] != priorities[i]) return false;
    }
    return answers.weights == weights;
  }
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
