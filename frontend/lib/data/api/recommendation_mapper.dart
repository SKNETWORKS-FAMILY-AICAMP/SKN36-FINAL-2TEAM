import '../models/recommendation.dart';
import '../repositories.dart';

/// 백엔드 응답 이름(snake_case, 점수 0~100)을 화면 모델로 바꾸는 유일한 곳.
///
/// 세부 이름은 확정 전이다. 상세 명세 V0.1을 보고 지었으므로, 실제 API를 연결할 때
/// 최신 명세와 다시 맞춘다. 요구사항대로 미리 넣은 이름: item_id, station_name, trade_count,
/// excluded_items(뺀 동), unverified_items(통근 미확인 동), detail(회원에게만 오는 값).
RecommendationResult recommendationFromJson(Map<String, dynamic> data) {
  try {
    return RecommendationResult(
      id: data['recommendation_id'] as String,
      ranked: _regions(data['items']),
      excluded: _regions(data['excluded_items']),
      unverified: _regions(data['unverified_items']),
      usesFixtureData: data['uses_fixture_data'] as bool? ?? false,
    );
  } on TypeError {
    // 명세와 다른 응답이 오면 화면이 계산 중에 멈추지 않도록 실패로 알린다.
    throw const DataException(unreadableResponseMessage);
  }
}

/// 실제 비회원 추천 응답을 화면 모델로 바꾼다. 옛 [recommendationFromJson]은 그대로 둔다.
RecommendationResult guestRecommendationFromJson(
  Map<String, dynamic> data, {
  required String id,
}) {
  try {
    final lists = data['lists'] as List<dynamic>? ?? const [];
    Map<String, dynamic>? chosen;
    for (final entry in lists) {
      final list = entry as Map<String, dynamic>;
      if (list['list_type'] == 'DEFAULT') {
        chosen = list;
        break;
      }
    }
    chosen ??= lists.isEmpty ? null : lists.first as Map<String, dynamic>;
    final items = chosen?['items'] as List<dynamic>? ?? const [];
    final warnings = data['warnings'] as List<dynamic>? ?? const [];
    return RecommendationResult(
      id: id,
      ranked: [
        for (final item in items) _guestRegion(item as Map<String, dynamic>),
      ],
      excluded: const [],
      unverified: const [],
      usesFixtureData: warnings.any(
        (warning) =>
            warning is Map<String, dynamic> &&
            warning['code'] == 'FIXTURE_DATA',
      ),
    );
  } on TypeError {
    throw const DataException(unreadableResponseMessage);
  }
}

RecommendedRegion _guestRegion(Map<String, dynamic> json) {
  final dongId = json['admin_dong_id'] as String;
  return RecommendedRegion(
    itemId: dongId,
    admCode: dongId,
    district: json['district_name'] as String,
    name: json['dong_name'] as String,
    overallRank: json['total_rank'] as int?,
    totalScore: (json['score'] as num?)?.toDouble(),
  );
}

/// [recommendationFromJson]의 반대. 비회원 결과를 기기에 잠깐 보관할 때만 쓴다.
/// 서버로는 보내지 않는다(결정 17번). 비회원 결과에는 자세한 값이 없어서 옮기지 않는다.
Map<String, dynamic> recommendationToJson(RecommendationResult result) => {
  'recommendation_id': result.id,
  'uses_fixture_data': result.usesFixtureData,
  'items': [
    for (final region in result.ranked)
      {
        'item_id': region.itemId,
        'rank': region.overallRank,
        'total_score': region.totalScore,
        'region': {
          'adm_cd': region.admCode,
          'district_name': region.district,
          'neighborhood_name': region.name,
        },
      },
  ],
};

/// 화면의 0~100 비중을 합이 1인 요청 값으로 바꾼다.
Map<String, double> weightsToJson(Weights weights) => {
  for (final kind in ScoreKind.values) _scoreNames[kind]!: weights.ratio(kind),
};

const _scoreNames = {
  ScoreKind.housing: 'housing_cost',
  ScoreKind.commute: 'commute',
  ScoreKind.infrastructure: 'infrastructure',
};

List<RecommendedRegion> _regions(Object? json) => [
  for (final item in (json as List<dynamic>? ?? const []))
    _region(item as Map<String, dynamic>),
];

RecommendedRegion _region(Map<String, dynamic> json) {
  final region = json['region'] as Map<String, dynamic>;
  final detail = json['detail'] as Map<String, dynamic>?;
  return RecommendedRegion(
    itemId: json['item_id'] as String,
    admCode: region['adm_cd'] as String,
    district: region['district_name'] as String,
    name: region['neighborhood_name'] as String,
    overallRank: json['rank'] as int?,
    totalScore: _score(json['total_score']),
    detail: detail == null ? null : _detail(detail),
  );
}

RegionDetail _detail(Map<String, dynamic> json) {
  final scores = json['scores'] as Map<String, dynamic>;
  final prices = json['prices'] as Map<String, dynamic>;
  final housing = json['housing'] as Map<String, dynamic>;
  return RegionDetail(
    scores: _scoreMap(scores),
    contributions: _scoreMap(
      scores['contributions'] as Map<String, dynamic>? ?? const {},
    ),
    eligible: json['eligible'] as bool,
    matchingTrades: housing['local_matching_count'] as int,
    tradesByType: Map<String, int>.from(
      housing['count_by_type'] as Map<String, dynamic>,
    ),
    sizeExcludedTrades: housing['size_excluded_count'] as int,
    localTrades: prices['local_count'] as int,
    wideTrades: prices['wide_count'] as int,
    leaseLocalTrades: prices['lease_local_count'] as int,
    depositWon: prices['deposit_median'] as int?,
    rentWon: prices['rent_median'] as int?,
    depositBins: _bins(prices['deposit_bins']),
    rentBins: _bins(prices['rent_bins']),
    leaseBins: _bins(prices['lease_bins']),
    isFictional: json['is_fictional'] as bool? ?? false,
    commute: _commute(json['commute'] as Map<String, dynamic>),
    facilities: [
      for (final f in json['facilities'] as List<dynamic>)
        _facility(f as Map<String, dynamic>),
    ],
  );
}

List<PriceBin> _bins(Object? json) => [
  for (final bin in json as List<dynamic>)
    PriceBin(
      (bin as Map<String, dynamic>)['label'] as String,
      bin['count'] as int,
    ),
];

Map<ScoreKind, double> _scoreMap(Map<String, dynamic> json) => {
  for (final MapEntry(key: kind, value: name) in _scoreNames.entries)
    kind: ?_score(json[name]),
};

/// 화면은 0~100점을 쓴다. 서버가 0~1로 바꾸면 여기에서만 100을 곱한다.
double? _score(Object? value) => (value as num?)?.toDouble();

CommuteInfo _commute(Map<String, dynamic> json) => CommuteInfo(
  verified: json['status'] == 'AVAILABLE',
  averageMinutes: (json['average_minutes'] as num?)?.toDouble(),
  withinLimitRatio: (json['within_limit_ratio'] as num?)?.toDouble(),
  points: [
    for (final p in json['points'] as List<dynamic>)
      if (p case final Map<String, dynamic> point)
        CommutePoint(
          pointNo: point['point_no'] as int,
          minutes: (point['commute_minutes'] as num?)?.round(),
          tradeCount: point['trade_count'] as int,
          stationName: point['station_name'] as String?,
          x: (point['map_x'] as num?)?.toDouble(),
          y: (point['map_y'] as num?)?.toDouble(),
        ),
  ],
);

FacilityInfo _facility(Map<String, dynamic> json) => FacilityInfo(
  json['facility_type'] as String,
  json['count'] as int?,
  _score(json['score']),
);
