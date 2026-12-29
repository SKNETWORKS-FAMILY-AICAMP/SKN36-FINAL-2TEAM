import 'dart:math' as math;

import '../api/api_envelope.dart';
import '../api/recommendation_mapper.dart';
import '../models/conditions.dart';
import '../models/recommendation.dart';
import '../repositories.dart';
import 'fake_commute.dart';
import 'fake_regions.dart';
import 'real_regions.dart';

/// 서버 대신 계산해 주는 가짜 추천.
///
/// 백엔드와 같은 모양의 응답을 만든 뒤 실제와 같은 변환 코드로 읽는다.
/// 그래서 실제 API로 바꿀 때 화면과 변환 코드를 그대로 쓸 수 있다.
class FakeRecommendationRepository implements RecommendationRepository {
  FakeRecommendationRepository({
    this.isMember = _never,
    this.stageDelay = const Duration(milliseconds: 210),
  });

  static bool _never() => false;

  /// 지금 부르는 사람이 회원인지. 실제 서버는 로그인 토큰을 보고 안다.
  final bool Function() isMember;
  final Duration stageDelay;
  int _sequence = 0;

  @override
  bool get reportsStages => true;

  @override
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  }) async {
    if (onStage != null) {
      for (final stage in RecommendStage.values) {
        onStage(stage);
        await Future<void>.delayed(stageDelay);
      }
    }
    return recommendationFromJson(
      unwrapEnvelope(_response(request, weightsToJson(weights))),
    );
  }

  Map<String, dynamic> _response(
    RecommendRequest request,
    Map<String, double> weights,
  ) {
    final limit = request.commuteLimitMinutes;
    if (limit == null || limit <= 0) return _error('PLAN_INCOMPLETE');
    if (weights.values.every((w) => w == 0)) return _error('INVALID_WEIGHTS');

    final id = 'fake-recommendation-${++_sequence}';
    final minutes = fakeCommuteMinutes(request.destination);
    final ranked = <Map<String, dynamic>>[];
    final excluded = <Map<String, dynamic>>[];
    final unverified = <Map<String, dynamic>>[];
    for (final (index, region) in fakeRegions.indexed) {
      final average = minutes[region.code];
      final item = _item(id, index, region, average, request, limit, weights);
      // 통근 비중이 0이면 시간을 몰라도 나머지 점수로 순위를 매긴다.
      if (average == null && weights['commute']! > 0) {
        unverified.add(item);
      } else if (average != null && average > limit) {
        excluded.add(item);
      } else {
        ranked.add(item);
      }
    }
    // 반올림 전 점수로 정렬하고, 같으면 자료 순서로 둔다.
    final order = {for (final (index, item) in ranked.indexed) item: index};
    ranked.sort((a, b) {
      final byScore = (b['total_score'] as double).compareTo(
        a['total_score'] as double,
      );
      return byScore != 0 ? byScore : order[a]!.compareTo(order[b]!);
    });
    for (final (index, item) in ranked.indexed) {
      item['rank'] = index + 1;
    }
    double time(Map<String, dynamic> item) =>
        ((item['detail'] as Map)['commute'] as Map)['average_minutes']
            as double;
    excluded.sort((a, b) => time(a).compareTo(time(b)));

    final member = isMember();
    if (!member) {
      for (final item in ranked) {
        item.remove('detail');
      }
    }
    return {
      'success': true,
      'data': {
        'recommendation_id': id,
        'items': ranked,
        'excluded_items': member ? excluded : const <Object>[],
        'unverified_items': member ? unverified : const <Object>[],
      },
      'meta': {'request_id': 'fake-request'},
    };
  }

  Map<String, dynamic> _item(
    String recommendationId,
    int index,
    FakeRegion region,
    double? average,
    RecommendRequest request,
    int limit,
    Map<String, double> weights,
  ) {
    final real = realRegions[region.code];
    final contracts = real?.priceContracts ?? const <RentContract>[];
    final fitting = contracts.where((c) => _fits(c, request)).length;
    final facilityScores = _facilityScores(region);
    final scores = <String, double>{
      'housing_cost': real == null
          ? region.housing
          : 100 * fitting / contracts.length,
      if (average != null) 'commute': math.max(0, 100 - 50 * average / limit),
      'infrastructure': _lifeScore(region, facilityScores, request.lifeLevels),
    };
    final ranks = average != null || weights['commute'] == 0;
    final contributions = {
      if (ranks)
        for (final MapEntry(:key, :value) in scores.entries)
          key: value * weights[key]!,
    };
    final trades = real == null
        ? _tradesByType(index, region, request)
        : _realTradesByType(real, fitting, request);
    final counted = _total(trades.values);
    final sizeExcluded = real == null
        ? region.trades - counted
        : request.size.isAny ||
              !request.housingTypes.contains(housingWithoutSize)
        ? 0
        : _fitCount(real, housingWithoutSize, request);
    final times = [
      for (final (index, p) in region.points.indexed)
        average == null
            ? null
            : real?.commuteTo(request.destination).$2[index] ?? average + p.gap,
    ];
    final within = _total([
      for (final (index, p) in region.points.indexed)
        if (times[index] case final time? when time <= limit) p.trades,
    ]);
    final wide = region.wideTrades;
    return {
      'item_id': '$recommendationId-${region.code}',
      'rank': null,
      'total_score': ranks
          ? contributions.values.fold(0.0, (sum, v) => sum + v)
          : null,
      'region': {
        'adm_cd': region.code,
        'district_name': region.district,
        'neighborhood_name': region.name,
      },
      'detail': {
        // 서버에는 없는 값이다. 가상 자료를 실제처럼 보여 주지 않으려고 넣는다.
        'is_fictional': real == null,
        'eligible': average != null && average <= limit && counted >= 10,
        'scores': {...scores, 'contributions': contributions},
        'housing': {
          'local_matching_count': counted,
          'count_by_type': trades,
          'size_excluded_count': sizeExcluded,
        },
        'prices': {
          'deposit_median': region.deposit * 10000,
          'rent_median': region.rent * 10000,
          'local_count': region.localTrades,
          'wide_count': wide,
          'lease_local_count': region.leaseTrades,
          'deposit_bins': _bins(
            const [
              '500 미만',
              '500~999',
              '1,000~1,499',
              '1,500~1,999',
              '2,000 이상',
            ],
            real == null
                ? _share(
                    wide,
                    _depositParts[region.code] ?? const [1, 3, 5, 3, 1],
                  )
                : _countBins(
                    [for (final c in contracts) c.deposit],
                    const [500, 1000, 1500, 2000],
                  ),
          ),
          'rent_bins': _bins(
            const ['40 미만', '40~49', '50~59', '60~69', '70 이상'],
            real != null
                ? _countBins(
                    [for (final c in contracts) c.rent],
                    const [40, 50, 60, 70],
                  )
                : _share(
                    wide,
                    region.rent < 55
                        ? const [2, 6, 4, 2, 1]
                        : region.rent < 60
                        ? const [1, 3, 7, 4, 2]
                        : const [1, 2, 4, 6, 3],
                  ),
          ),
          'lease_bins': real == null
              ? _leaseBins(region)
              : [
                  for (final (label, count) in real.leaseBins)
                    {'label': label, 'count': count},
                ],
        },
        'commute': {
          'status': average == null ? 'NOT_VERIFIED' : 'AVAILABLE',
          'average_minutes': average,
          'within_limit_ratio': average == null
              ? null
              : within / _total(region.points.map((p) => p.trades)),
          'points': [
            for (final (index, p) in region.points.indexed)
              {
                'point_no': index + 1,
                'commute_minutes': times[index],
                'trade_count': p.trades,
                'station_name': p.station,
                'map_x': p.x,
                'map_y': p.y,
              },
          ],
        },
        'facilities': [
          for (final (index, name) in facilityOptions.indexed)
            {
              'facility_type': name,
              'count': region.facilityCounts[index],
              'score': facilityScores[name],
            },
        ],
      },
    };
  }

  /// 보증금과 월세가 둘 다 희망 금액 안인 계약인지. 적지 않은 금액은 따지지 않는다.
  static bool _fits(RentContract contract, RecommendRequest request) =>
      contract.deposit * 10000 <= (request.depositMaxWon ?? double.infinity) &&
      contract.rent * 10000 <= (request.rentMaxWon ?? double.infinity);

  static int _fitCount(
    RealRegion real,
    String type,
    RecommendRequest request,
  ) => real.contractsOf(type).where((c) => _fits(c, request)).length;

  static int _total(Iterable<int> counts) =>
      counts.fold(0, (sum, count) => sum + count);

  /// [edges]로 나눈 구간마다 값이 몇 개인지 센다.
  static List<int> _countBins(List<int> values, List<int> edges) {
    final counts = List.filled(edges.length + 1, 0);
    for (final value in values) {
      counts[edges.where((edge) => value >= edge).length]++;
    }
    return counts;
  }

  /// 실제 계약에서 고른 집 종류마다 조건에 맞는 거래를 센다.
  Map<String, int> _realTradesByType(
    RealRegion real,
    int fitting,
    RecommendRequest request,
  ) => {
    if (request.housingTypes.isEmpty) '전체': fitting,
    for (final type in request.housingTypes)
      if (request.size.isAny || type != housingWithoutSize)
        type: _fitCount(real, type, request),
  };

  /// 집 종류를 여러 개 고르면 합쳐 세고, 전용면적을 적으면 단독·다가구를 뺀다(결정 16번).
  Map<String, int> _tradesByType(
    int index,
    FakeRegion region,
    RecommendRequest request,
  ) {
    final types = request.housingTypes;
    if (types.isEmpty) return {'전체': region.trades};
    const parts = [5, 4, 3, 2];
    final counts = _share(region.trades, [
      for (var i = 0; i < types.length; i++) parts[(i + index) % 4],
    ]);
    return {
      for (final (i, type) in types.indexed)
        if (request.size.isAny || type != housingWithoutSize) type: counts[i],
    };
  }

  /// 시설 14종의 점수. 가짜 점수는 더한 차이가 0이라 평균이 생활 점수와 같다.
  Map<String, double?> _facilityScores(FakeRegion region) {
    if (realRegions[region.code] case final real?) {
      return Map.fromIterables(facilityOptions, real.facilityScores);
    }
    const gaps = [3, -8, -3, 5, 2, 14, 8, -2, 10, -10, 9, 7, -15, -20];
    var order = region.lifeShift;
    return {
      for (final name in facilityOptions)
        name: name == facilityWithoutData
            ? null
            : region.life + gaps[order++ % gaps.length],
    };
  }

  /// 분류 점수를 단계별 비중으로 평균한다. 안 봐요 0, 보통은 자료가 있는 시설 수,
  /// 중요해요는 어느 분류든 6이다.
  double _lifeScore(
    FakeRegion region,
    Map<String, double?> scores,
    Map<String, LifeLevel> levels,
  ) {
    var total = 0.0;
    var sum = 0.0;
    for (final MapEntry(key: group, value: names) in facilityGroups.entries) {
      final known = [for (final name in names) ?scores[name]];
      if (known.isEmpty) continue;
      final weight = switch (levels[group] ?? LifeLevel.normal) {
        LifeLevel.off => 0,
        LifeLevel.normal => known.length,
        LifeLevel.high => 6,
      };
      total += weight;
      sum += weight * known.reduce((a, b) => a + b) / known.length;
    }
    return total == 0 ? region.life : sum / total;
  }

  static const _depositParts = {
    'sinnae': [2, 6, 8, 2, 1],
    'gayang': [1, 4, 5, 2, 1],
    'gangil': [1, 3, 6, 4, 2],
  };

  List<Map<String, Object>> _leaseBins(FakeRegion region) {
    final low = _comma(region.leaseBase - 4000);
    return _bins([
      '$low 미만',
      '$low~${_comma(region.leaseBase - 1)}',
      '${_comma(region.leaseBase)} 이상',
    ], _share(math.max(30, region.leaseTrades + 20), const [2, 5, 3]));
  }

  static String _comma(int value) =>
      value.toString().replaceAllMapped(RegExp(r'\B(?=(\d{3})+$)'), (_) => ',');

  static List<Map<String, Object>> _bins(
    List<String> labels,
    List<int> counts,
  ) => [
    for (final (index, label) in labels.indexed)
      {'label': label, 'count': counts[index]},
  ];

  /// 비율대로 나누고 남는 수는 마지막 칸에 넣어 합계를 맞춘다.
  static List<int> _share(int total, List<int> parts) {
    final sum = parts.reduce((a, b) => a + b);
    final counts = [for (final part in parts) total * part ~/ sum];
    counts[counts.length - 1] += total - counts.reduce((a, b) => a + b);
    return counts;
  }

  Map<String, dynamic> _error(String code) => {
    'success': false,
    'error': {'code': code, 'message': code},
    'meta': {'request_id': 'fake-request'},
  };
}
