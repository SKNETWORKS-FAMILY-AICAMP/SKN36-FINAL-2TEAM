import '../models/answers.dart';
import '../models/conditions.dart';
import '../models/life_type.dart';
import '../models/recommendation.dart';
import '../repositories.dart';
import 'fake_auth_repository.dart';
import 'fake_recommendation_repository.dart';

/// 회원의 최근 추천을 메모리에만 두는 가짜 저장소. 앱을 다시 켜면 비워진다.
/// 전에 써 본 회원으로 체험하면 예시 추천 6개와 지난번 순서를 넣어 둔다.
class FakeRecordRepository implements RecordRepository {
  FakeRecordRepository(this._auth, {this._now = DateTime.now});

  static const recentLimit = 10;
  static const pinLimit = 5;

  final FakeAuthRepository _auth;
  final DateTime Function() _now;
  List<PastRecommendation> _items = [];
  WeightSettings? _lastWeights;
  bool _seeded = false;

  @override
  Future<List<PastRecommendation>> recents() async {
    await _seedExamples();
    return List.unmodifiable(_items);
  }

  @override
  Future<void> save(PastRecommendation item) async {
    await _seedExamples();
    final index = _items.indexWhere((old) => old.id == item.id);
    if (index >= 0) {
      _items[index] = item.withPin(_items[index].isPinned);
    } else {
      _items.insert(0, item);
    }
    var left = recentLimit;
    _items = [
      for (final entry in _items)
        if (entry.isPinned || left-- > 0) entry,
    ];
  }

  @override
  Future<bool> setPinned(String id, {required bool pinned}) async {
    if (pinned && _items.where((item) => item.isPinned).length >= pinLimit) {
      return false;
    }
    _items = [
      for (final item in _items) item.id == id ? item.withPin(pinned) : item,
    ];
    return true;
  }

  @override
  Future<void> delete(String id) async =>
      _items = [..._items.where((item) => item.id != id)];

  @override
  Future<WeightSettings?> lastWeights() async {
    await _seedExamples();
    return _lastWeights;
  }

  @override
  Future<void> saveWeights(WeightSettings settings) async =>
      _lastWeights = settings;

  @override
  Future<List<ExampleRecommendation>> examples() async => [
    for (final (index, person) in _people.indexed)
      ExampleRecommendation(
        name: person.name,
        title: person.title,
        description: person.description,
        item: await _makeExample(
          'person-$index',
          _now(),
          person.conditions,
          weights: person.weights,
          lifeType: person.lifeType,
        ),
      ),
  ];

  Future<void> _seedExamples() async {
    if (_seeded || !_auth.hasUsedBefore) return;
    _seeded = true;
    const priorOrder = [
      ScoreKind.commute,
      ScoreKind.housing,
      ScoreKind.infrastructure,
    ];
    _lastWeights ??= WeightSettings(
      priorities: priorOrder,
      weights: Weights.fromPriorities(priorOrder),
    );
    for (final (index, example) in _examples.indexed) {
      final (days, place, minutes, deposit, rent, housing, areas) = example;
      _items.insert(
        0,
        await _makeExample(
          'example-$index',
          _now().subtract(Duration(days: days)),
          {
            ConditionKey.destination: place,
            ConditionKey.commute: minutes,
            ConditionKey.deposit: deposit * 10000,
            ConditionKey.rent: rent * 10000,
            ConditionKey.housing: housing,
            ConditionKey.facilities: [index.isOdd ? '운동시설' : '마트'],
            if (areas.isNotEmpty) ConditionKey.area: areas,
          },
          lifeType: index.isOdd ? LifeType.health : LifeType.convenience,
        ),
      );
    }
  }

  Future<PastRecommendation> _makeExample(
    String id,
    DateTime madeAt,
    Map<ConditionKey, Object> values, {
    Weights? weights,
    LifeType lifeType = LifeType.convenience,
  }) async {
    final resolvedWeights = weights ?? Weights.standard;
    final order = [...ScoreKind.values]
      ..sort((a, b) => resolvedWeights.of(b).compareTo(resolvedWeights.of(a)));
    final answers = Answers()
      ..priorities = List.unmodifiable(order)
      ..weights = resolvedWeights
      ..lifeType = lifeType;
    values.forEach((key, value) {
      answers.conditions[key] = ConditionField(value: value, confirmed: true);
    });
    final result = await FakeRecommendationRepository(
      isMember: () => true,
      stageDelay: Duration.zero,
    ).recommend(answers.request, answers.weights);
    final inArea = result.top(districts: answers.districts);
    return PastRecommendation(
      id: id,
      madeAt: madeAt,
      answers: answers,
      result: result,
      shown: inArea.isEmpty ? result.top() : inArea,
      isExample: true,
    );
  }
}

/// 며칠 전, 출근하는 곳, 분, 보증금, 월세(만 원), 집 종류, 관심 동네.
const _examples = [
  (30, '건대입구역', 50, 500, 50, ['빌라'], <String>[]),
  (21, '시청역', 45, 1000, 65, ['오피스텔'], ['마포구', '서대문구']),
  (12, '여의도역', 50, 1000, 60, ['오피스텔', '빌라'], <String>[]),
  (8, '여의도역', 40, 1000, 60, ['오피스텔', '빌라'], ['영등포구', '동작구']),
  (5, '강남역', 40, 1000, 65, ['오피스텔', '빌라'], ['관악구', '동작구']),
  (2, '강남역', 45, 1000, 65, ['오피스텔', '빌라'], <String>[]),
];

/// 지우는 서비스 소개 영상과 같은 조건이다.
const _people = [
  (
    name: '지우',
    title: '지우의 첫 출근 준비',
    description: '27세 직장인 · 운동과 장보기가 편한 첫 독립을 준비해요.',
    conditions: <ConditionKey, Object>{
      ConditionKey.destination: '강남역',
      ConditionKey.commute: 40,
      ConditionKey.deposit: 10000000,
      ConditionKey.rent: 650000,
      ConditionKey.housing: ['오피스텔', '빌라', '단독·다가구'],
      ConditionKey.facilities: ['운동시설', '마트'],
    },
    weights: Weights(housing: 25, commute: 55, infrastructure: 20),
    lifeType: LifeType.health,
  ),
  (
    name: '수현',
    title: '수현의 첫 자취 준비',
    description: '22세 대학생 · 공부할 곳과 편의시설이 가까우면 좋겠어요.',
    conditions: <ConditionKey, Object>{
      ConditionKey.destination: '성수역',
      ConditionKey.commute: 50,
      ConditionKey.deposit: 5000000,
      ConditionKey.rent: 550000,
      ConditionKey.housing: ['오피스텔'],
      ConditionKey.facilities: ['스터디카페', '서점', '편의점'],
    },
    weights: Weights.standard,
    lifeType: LifeType.growth,
  ),
];
