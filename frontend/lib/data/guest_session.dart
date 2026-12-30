import 'dart:async';
import 'dart:convert';

import '../platform/guest_storage.dart';
import 'api/recommendation_mapper.dart';
import 'models/answers.dart';
import 'models/conditions.dart';
import 'models/finance.dart';
import 'models/life_type.dart';
import 'models/recommendation.dart';

/// 비회원이 실수로 나갔을 때 되살릴 내용.
///
/// 정한 값(챗봇이 뽑아 아직 확인하지 않은 값 포함), 진행 단계, 추천 결과만 둔다.
/// 대화 원문은 기기에 남기지 않는다.
class GuestSnapshot {
  const GuestSnapshot({
    required this.answers,
    required this.step,
    this.financeShown = false,
    this.isChoosingLifeType = false,
    this.hadLegacyLifeLevels = false,
    this.result,
  });

  final Answers answers;
  final int step;

  /// 예산 계산 결과를 펼쳐 두었는지.
  final bool financeShown;

  /// 확인 카드를 마치고 생활유형을 확인하는 단계였는지.
  final bool isChoosingLifeType;

  /// 예전 형식(분류 단계 life_levels만 있고 확인한 유형이 없음)에서 읽었는지.
  final bool hadLegacyLifeLevels;
  final RecommendationResult? result;
}

/// 비회원 임시 보관: 사용자 기기에만 최대 1시간(결정 24번, BL-041).
///
/// 보관, 읽기, 삭제 규칙은 모두 여기에 있다. 서버로는 보내지 않는다.
class GuestSession {
  GuestSession(this._storage, {this._now = DateTime.now});

  static const keepFor = Duration(hours: 1);

  /// 보관하는 모양을 바꾸면 올린다. 예전 버전(3, 4)은 추측 없이 빠진 확인만 다시 묻는다.
  static const _formatVersion = 5;
  static const _supportedLegacyVersions = {3, 4};

  final GuestStorage _storage;
  final DateTime Function() _now;
  bool _failed = false;
  DateTime? _savedAt;
  Timer? _expiry;
  GuestSnapshot? _found;

  /// 지금 이 기기에 보관할 수 있는지. 화면의 안내 문구도 이 값을 따른다.
  bool get isAvailable => _storage.isAvailable && !_failed;

  /// 다시 들어왔을 때 찾은 내용이 있고, 이어서 할지 아직 고르지 않았는지.
  bool get hasFound => _found != null;

  /// 앱을 열 때 한 번 부른다.
  Future<void> open() async {
    if (!isAvailable) return;
    try {
      final text = await _storage.read();
      if (text == null) return;
      final json = jsonDecode(text) as Map<String, dynamic>;
      final version = json['version'];
      if (version != _formatVersion &&
          !_supportedLegacyVersions.contains(version)) {
        return await clear();
      }
      _savedAt = DateTime.fromMillisecondsSinceEpoch(json['saved_at'] as int);
      if (_isExpired) return await clear();
      _found = _snapshotFromJson(json['content'] as Map<String, dynamic>);
      _startTimer();
    } on Object {
      // 값이 깨진 이유가 무엇이든 되살리지 않고 지운다.
      await clear();
    }
  }

  /// 찾은 내용을 꺼낸다. 고르는 사이에 지워졌거나 1시간이 지났으면 null이다.
  GuestSnapshot? takeFound() {
    final found = _isExpired ? null : _found;
    _found = null;
    return found;
  }

  /// 조건이 바뀌거나 추천 결과를 받을 때만 부른다. 부를 때마다 1시간을 새로 센다.
  Future<void> save(GuestSnapshot snapshot) async {
    if (!isAvailable) return;
    final savedAt = _now();
    _savedAt = savedAt;
    _startTimer();
    try {
      await _storage.write(
        jsonEncode({
          'version': _formatVersion,
          'saved_at': savedAt.millisecondsSinceEpoch,
          'content': _snapshotToJson(snapshot),
        }),
      );
    } on Object {
      // 저장 공간이 모자라면 옛 값이 남으므로 지우고, 보관 없이 계속한다.
      _failed = true;
      await clear();
    }
  }

  Future<void> clear() async {
    _expiry?.cancel();
    _savedAt = null;
    try {
      await _storage.delete();
    } on Object {
      _failed = true;
    }
  }

  /// 기기가 잠든 동안에는 타이머가 늦을 수 있어, 화면으로 돌아올 때도 부른다.
  /// 보고 있는 화면은 바꾸지 않는다.
  Future<void> clearIfExpired() async {
    if (_savedAt != null && _isExpired) await clear();
  }

  void dispose() => _expiry?.cancel();

  bool get _isExpired {
    final savedAt = _savedAt;
    if (savedAt == null) return true;
    final elapsed = _now().difference(savedAt);
    // 기기 시계를 되돌리면 음수가 된다. 얼마나 지났는지 모르므로 지난 것으로 본다.
    return elapsed.isNegative || elapsed >= keepFor;
  }

  void _startTimer() {
    _expiry?.cancel();
    _expiry = Timer(keepFor - _now().difference(_savedAt!), clear);
  }
}

Map<String, dynamic> _snapshotToJson(GuestSnapshot snapshot) {
  final answers = snapshot.answers;
  return {
    'conditions': {
      for (final MapEntry(:key, value: field) in answers.conditions.entries)
        key.name: {
          'value': field.value,
          'confirmed': field.confirmed,
          'deleted': field.deleted,
          'unknown': field.unknown,
        },
    },
    'size': switch (answers.size) {
      null => null,
      final size => [size.min, size.max],
    },
    'deposit_min': answers.depositMinWon,
    'priorities': [for (final kind in answers.priorities) kind.name],
    'save_mode': answers.saveMode,
    'finance': {
      for (final MapEntry(:key, value: won) in answers.finance.values.entries)
        key.name: won,
    },
    'expense_items': answers.finance.expenseByItem,
    'weights': [for (final kind in ScoreKind.values) answers.weights.of(kind)],
    'life_type': answers.lifeType?.name,
    'step': snapshot.step,
    'finance_shown': snapshot.financeShown,
    'is_choosing_life_type': snapshot.isChoosingLifeType,
    'result': switch (snapshot.result) {
      null => null,
      final result => recommendationToJson(result),
    },
  };
}

/// 형식이 다르면 오류를 던진다. 부르는 쪽에서 값을 지운다.
GuestSnapshot _snapshotFromJson(Map<String, dynamic> json) {
  final answers = Answers();
  final conditions = json['conditions'] as Map<String, dynamic>;
  for (final key in ConditionKey.values) {
    answers.conditions[key] = _fieldFromJson(
      key,
      conditions[key.name] as Map<String, dynamic>,
    );
  }
  final size = json['size'] as List<dynamic>?;
  final weights = List<int>.from(json['weights'] as List<dynamic>);
  final rawPriorities = json['priorities'] as List<dynamic>?;
  final parsedPriorities = <ScoreKind>[
    if (rawPriorities != null)
      for (final item in rawPriorities) ScoreKind.values.byName(item as String),
  ];
  final distinctPriorities = <ScoreKind>[];
  for (final kind in parsedPriorities) {
    if (!distinctPriorities.contains(kind)) distinctPriorities.add(kind);
  }
  final lifeType = json['life_type'] as String?;
  final legacyLevels = json['life_levels'] as Map<String, dynamic>?;
  final result = json['result'] as Map<String, dynamic>?;
  answers
    ..size = size == null
        ? null
        : SizeRange(
            min: (size[0] as num?)?.toDouble(),
            max: (size[1] as num?)?.toDouble(),
          )
    ..depositMinWon = json['deposit_min'] as int?
    ..priorities = List.unmodifiable(distinctPriorities)
    ..saveMode = json['save_mode'] as bool
    ..finance = FinanceInput({
      for (final MapEntry(key: name, value: won)
          in (json['finance'] as Map<String, dynamic>).entries)
        FinanceKey.values.byName(name): won as int,
    }, Map<String, int>.from(json['expense_items'] as Map<String, dynamic>))
    ..weights = Weights(
      housing: weights[ScoreKind.housing.index],
      commute: weights[ScoreKind.commute.index],
      infrastructure: weights[ScoreKind.infrastructure.index],
    )
    ..lifeType = lifeType == null ? null : LifeType.values.byName(lifeType);
  return GuestSnapshot(
    answers: answers,
    step: json['step'] as int,
    financeShown: json['finance_shown'] as bool,
    isChoosingLifeType: (json['is_choosing_life_type'] as bool?) ?? false,
    hadLegacyLifeLevels:
        lifeType == null && legacyLevels != null && legacyLevels.isNotEmpty,
    result: result == null ? null : recommendationFromJson(result),
  );
}

ConditionField _fieldFromJson(ConditionKey key, Map<String, dynamic> json) {
  final value = json['value'];
  return ConditionField(
    value: switch (key) {
      ConditionKey.destination || ConditionKey.age => value as String?,
      ConditionKey.commute ||
      ConditionKey.deposit ||
      ConditionKey.rent => value as int?,
      ConditionKey.housing || ConditionKey.facilities || ConditionKey.area =>
        value == null ? null : List<String>.from(value as List<dynamic>),
    },
    confirmed: json['confirmed'] as bool,
    deleted: json['deleted'] as bool,
    unknown: json['unknown'] as bool,
  );
}
