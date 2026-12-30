import 'dart:math' as math;

import 'conditions.dart';

/// 1·2·3순위에 차례대로 주는 비중(2026-12-30 결정). 바뀔 때 여기 한 곳만 고친다.
const _firstRank = 50, _secondRank = 30, _thirdRank = 20;
const priorityRankWeights = [_firstRank, _secondRank, _thirdRank];

/// 화면 문구에 넣는 '50 · 30 · 20' 모양.
final priorityRankWeightsText = priorityRankWeights.join(' · ');

/// 아직 순서를 정하기 전에 보여 주는 기본 순서.
const defaultPriorityOrder = [
  ScoreKind.housing,
  ScoreKind.commute,
  ScoreKind.infrastructure,
];

/// 우선순위를 '1 통근 · 2 주거비 · 3 생활' 모양으로 적는다.
String describePriorities(List<ScoreKind> order) =>
    [for (final (index, kind) in order.indexed) '${index + 1} ${kind.label}']
        .join(' · ');

/// 추천 비중. 화면에서는 0~100, 계산할 때는 합계로 나눈 비율을 쓴다.
class Weights {
  const Weights({
    required this.housing,
    required this.commute,
    required this.infrastructure,
  });

  /// 1·2·3순위 순서대로 [priorityRankWeights]를 넣은 비중.
  factory Weights.fromPriorities(List<ScoreKind> order) {
    final full = [
      ...order,
      for (final kind in defaultPriorityOrder)
        if (!order.contains(kind)) kind,
    ];
    final byKind = {
      for (final (index, kind) in full.take(3).indexed)
        kind: priorityRankWeights[index],
    };
    return Weights(
      housing: byKind[ScoreKind.housing]!,
      commute: byKind[ScoreKind.commute]!,
      infrastructure: byKind[ScoreKind.infrastructure]!,
    );
  }

  /// 순서를 정하기 전의 기본값. [defaultPriorityOrder] 순서대로 넣은 것과 같다.
  static const standard = Weights(
    housing: _firstRank,
    commute: _secondRank,
    infrastructure: _thirdRank,
  );

  final int housing;
  final int commute;
  final int infrastructure;

  int get total => housing + commute + infrastructure;
  bool get isZero => total == 0;

  int of(ScoreKind kind) => switch (kind) {
    ScoreKind.housing => housing,
    ScoreKind.commute => commute,
    ScoreKind.infrastructure => infrastructure,
  };

  double ratio(ScoreKind kind) => isZero ? 0 : of(kind) / total;

  /// 한 항목을 [value]로 바꾸고 나머지 둘이 원래 비율대로 나눠 갖는다.
  /// 그래서 합계는 늘 100이다.
  Weights balanced(ScoreKind kind, int value) {
    final next = value.clamp(0, 100);
    final rest = 100 - next;
    final others = [
      for (final other in ScoreKind.values)
        if (other != kind) other,
    ];
    final before = of(others[0]) + of(others[1]);
    final first = before == 0
        ? (rest / 2).round()
        : (rest * of(others[0]) / before).round();
    final values = {kind: next, others[0]: first, others[1]: rest - first};
    return Weights(
      housing: values[ScoreKind.housing]!,
      commute: values[ScoreKind.commute]!,
      infrastructure: values[ScoreKind.infrastructure]!,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is Weights &&
      other.housing == housing &&
      other.commute == commute &&
      other.infrastructure == infrastructure;

  @override
  int get hashCode => Object.hash(housing, commute, infrastructure);
}

enum ScoreKind {
  housing('주거비'),
  commute('통근'),
  infrastructure('생활');

  const ScoreKind(this.label);
  final String label;
}

/// 동 안의 출발 지점(대표점) 한 곳.
class CommutePoint {
  const CommutePoint({
    required this.pointNo,
    required this.minutes,
    required this.tradeCount,
    this.stationName,
    this.x,
    this.y,
  });

  final int pointNo;

  /// A, B, C… 화면에서 지점을 부르는 이름.
  String get letter => String.fromCharCode(64 + pointNo);

  /// 지도 그림(assets/map)의 좌표.
  final double? x;
  final double? y;

  /// null이면 경로를 찾지 못한 지점.
  final int? minutes;
  final int tradeCount;

  /// 걸어서 10분 안의 지하철역. 없으면 "버스 이용"으로 보여 준다.
  final String? stationName;
}

class CommuteInfo {
  const CommuteInfo({
    required this.verified,
    required this.points,
    this.averageMinutes,
    this.withinLimitRatio,
  });

  /// 경로를 찾은 대표점이 80% 이상일 때만 true(결정 3번).
  final bool verified;
  final List<CommutePoint> points;
  final double? averageMinutes;

  /// 희망 시간 안에 드는 거래 비율(0~1).
  final double? withinLimitRatio;

  List<int> get _found => [for (final p in points) ?p.minutes];
  int get foundCount => _found.length;
  int? get minMinutes => _found.isEmpty ? null : _found.reduce(math.min);
  int? get maxMinutes => _found.isEmpty ? null : _found.reduce(math.max);

  /// 지점이 1~2개면 범위를 보여 주지 않는다(결정 14번).
  bool get hasFewPoints => foundCount <= 2;
  bool get hasWideRange => !hasFewPoints && maxMinutes! - minMinutes! >= 15;

  /// 평균은 희망 시간 안인데 절반 넘는 거래가 더 걸리는 경우(결정 16번).
  bool get mostlyOverLimit => (withinLimitRatio ?? 1) < 0.5;
}

class FacilityInfo {
  const FacilityInfo(this.name, this.count, this.score);
  final String name;

  /// 자료가 없으면 null이고 0개가 아니다.
  final int? count;

  /// 0~100. 자료가 없으면 null이고 0점이 아니다.
  final double? score;
}

/// 금액 구간 하나와 거래 수.
class PriceBin {
  const PriceBin(this.label, this.count);
  final String label;
  final int count;
}

/// 추천된 동네 한 곳. 비회원은 [detail]이 없다. 서버가 보내지 않기 때문이다(12-23 결정).
class RecommendedRegion {
  const RecommendedRegion({
    required this.itemId,
    required this.admCode,
    required this.district,
    required this.name,
    required this.overallRank,
    required this.totalScore,
    this.detail,
  });

  /// 추천 한 번 안에서 이 동네를 가리키는 번호. 정책·계약서와 이을 때 쓴다(결정 21번).
  final String itemId;
  final String admCode;
  final String district;
  final String name;

  /// 서울 전체 순위. 순위를 매기지 않는 동은 null.
  final int? overallRank;

  /// 0~100. 반올림 전 값으로 정렬하고 화면에서만 반올림한다.
  final double? totalScore;
  final RegionDetail? detail;
}

/// 회원에게만 보여 주는 동네의 자세한 값.
class RegionDetail {
  const RegionDetail({
    required this.scores,
    required this.contributions,
    required this.eligible,
    required this.matchingTrades,
    required this.commute,
    required this.facilities,
    this.tradesByType = const {},
    this.sizeExcludedTrades = 0,
    this.localTrades = 0,
    this.wideTrades = 0,
    this.leaseLocalTrades = 0,
    this.depositWon,
    this.rentWon,
    this.depositBins = const [],
    this.rentBins = const [],
    this.leaseBins = const [],
    this.isFictional = false,
  });

  final Map<ScoreKind, double> scores;
  final Map<ScoreKind, double> contributions;

  /// 희망 통근 안이고 조건에 맞는 거래가 10건 이상인지.
  final bool eligible;
  final int matchingTrades;

  /// 고른 집 종류마다 센 거래 수.
  final Map<String, int> tradesByType;

  /// 면적 기준이 달라서 뺀 단독·다가구 거래 수.
  final int sizeExcludedTrades;

  /// 시세에 쓴 거래 수. 동 안에 30건이 안 되면 주변 500m까지 넓힌다.
  final int localTrades;
  final int wideTrades;
  final int leaseLocalTrades;
  final CommuteInfo commute;
  final List<FacilityInfo> facilities;
  final int? depositWon;
  final int? rentWon;
  final List<PriceBin> depositBins;
  final List<PriceBin> rentBins;
  final List<PriceBin> leaseBins;

  /// 가상 자료로 만든 동인지. 실제 서버는 보내지 않아서 늘 false다.
  final bool isFictional;

  bool get isWidened => localTrades < 30;

  /// 종합 점수에 가장 많이 더해진 항목.
  ScoreKind? get strongest {
    if (contributions.isEmpty) return null;
    return contributions.entries
        .reduce((a, b) => b.value > a.value ? b : a)
        .key;
  }

  /// 일곱 분류의 점수. 자료가 있는 시설만 평균한다.
  Map<String, double?> get groupScores {
    final byName = {for (final f in facilities) f.name: f.score};
    return {
      for (final MapEntry(key: group, value: names) in facilityGroups.entries)
        group: _average([for (final name in names) ?byName[name]]),
    };
  }

  static double? _average(List<double> scores) =>
      scores.isEmpty ? null : scores.reduce((a, b) => a + b) / scores.length;
}

/// 보고 있는 동 가운데 어느 동이 실제 자료이고 어느 동이 가상 값인지 알리는 글.
extension RegionSourceNote on Iterable<RecommendedRegion> {
  String get sourceNote {
    String names({required bool fictional}) => [
      for (final region in this)
        if (region.detail?.isFictional == fictional) region.name,
    ].join('·');
    final real = names(fictional: false);
    final fictional = names(fictional: true);
    if (real.isEmpty) return '금액·점수·시설·출발 지점은 모두 가상 값이에요.';
    if (fictional.isEmpty) return '금액·점수·시설·출발 지점은 실제 자료로 계산했어요.';
    return '$real은 실제 자료로 계산했고, $fictional은 가상 값이에요.';
  }
}

class RecommendationResult {
  const RecommendationResult({
    required this.id,
    required this.ranked,
    required this.excluded,
    required this.unverified,
    this.usesFixtureData = false,
  });

  final String id;

  /// 서버가 시험용 자료로 계산했다고 알렸는지.
  final bool usesFixtureData;

  /// 희망 통근 안에 드는 동의 순위(결정 13번).
  final List<RecommendedRegion> ranked;

  /// 평균 통근이 희망 시간을 넘어 기본 목록에서 뺀 동. 비회원은 비어 있다.
  final List<RecommendedRegion> excluded;

  /// 통근시간을 확인하지 못해 순위를 매기지 않은 동.
  final List<RecommendedRegion> unverified;

  RecommendedRegion? find(String itemId) {
    for (final region in [...ranked, ...excluded, ...unverified]) {
      if (region.itemId == itemId) return region;
    }
    return null;
  }

  /// 화면에 보여 줄 곳. 점수와 전체 순위는 바꾸지 않고 고르기만 한다.
  List<RecommendedRegion> top({
    bool onlyEligible = false,
    List<String> districts = const [],
    int count = 3,
  }) => ranked
      .where((r) => !onlyEligible || (r.detail?.eligible ?? false))
      .where((r) => districts.isEmpty || districts.contains(r.district))
      .take(count)
      .toList();
}

/// 추천 계산이 지나가는 단계.
enum RecommendStage {
  loadRegions('동네 자료 불러오기'),
  commute('통근시간 계산'),
  score('점수 계산'),
  rank('순위 정리');

  const RecommendStage(this.label);
  final String label;
}
