import 'dart:math' as math;

import '../models/conditions.dart';
import '../models/finance.dart';
import '../repositories.dart';
import 'fake_commute.dart';
import 'fake_regions.dart';
import 'real_regions.dart';

/// 서버 대신 예산을 계산한다. 모르는 금액을 0원으로 몰래 채우지 않는다.
class FakePlanRepository implements PlanRepository {
  /// 비슷한 조건의 거래가 이보다 적으면 시세와 견주지 않는다(12-28 결정).
  static const _minTrades = 30;

  @override
  Future<FinanceSummary?> calculateFinance(
    FinanceInput input,
    RecommendRequest request,
  ) async => _calculate(input, request);

  FinanceSummary? _calculate(FinanceInput input, RecommendRequest request) {
    final income = input[FinanceKey.income];
    final savings = input[FinanceKey.savings];
    final expenses = input[FinanceKey.expenses];
    final savingGoal = input[FinanceKey.savingGoal];
    final initialExtra = input[FinanceKey.initialExtra];
    final reserve = input[FinanceKey.reserve];
    if (income == null && savings == null && expenses == null) return null;

    final remaining = _sum([
      income,
      _minus(expenses),
      _minus(request.rentMaxWon),
    ]);
    final preparation = _sum([request.depositMaxWon, initialExtra]);
    final shortage = _atLeastZero(
      _sum([preparation, reserve, _minus(savings)]),
    );
    final cannotSave = (shortage ?? 0) > 0 && savingGoal == 0;
    return FinanceSummary(
      remainingWon: remaining,
      afterSavingWon: _sum([remaining, _minus(savingGoal)]),
      preparationWon: preparation,
      shortageWon: shortage,
      maxRentWon: _atLeastZero(
        _sum([income, _minus(expenses), _minus(savingGoal)]),
      ),
      maxDepositWon: _atLeastZero(
        _sum([savings, _minus(reserve), _minus(initialExtra)]),
      ),
      monthsToSave: shortage == 0
          ? 0
          : shortage == null || savingGoal == null || cannotSave
          ? null
          : (shortage / savingGoal).ceil(),
      cannotSave: cannotSave,
    );
  }

  @override
  Future<RentPlan> compareRent(
    FinanceInput input,
    RecommendRequest request,
  ) async {
    final maxRent = _calculate(input, request)?.maxRentWon;
    final (market, noMarketReason) = _marketRent(request);
    return RentPlan(
      maxRentWon: maxRent,
      marketRentWon: market,
      noMarketReason: noMarketReason,
      level: maxRent == null
          ? RentLevel.unknown
          : maxRent <= 0
          ? RentLevel.none
          : market == null
          ? RentLevel.noMarket
          : maxRent < market
          ? RentLevel.short
          : RentLevel.enough,
    );
  }

  /// 희망 통근 안에 드는 동의 월세(원) 가운데 값이나, 구하지 못한 까닭.
  /// 집 종류와 크기, 보증금 차이는 시세가 달라 보이게 한 가상 계산이다.
  (int?, NoMarketReason?) _marketRent(RecommendRequest request) {
    final limit = request.commuteLimitMinutes;
    if (request.destination == null || limit == null) {
      return (null, NoMarketReason.commuteUnknown);
    }
    final minutes = fakeCommuteMinutes(request.destination);
    final near = [
      for (final region in fakeRegions)
        if (minutes[region.code] case final time? when time <= limit) region,
    ];
    final trades = near.fold(
      0,
      (sum, region) => sum + _trades(region, request),
    );
    if (trades < _minTrades) return (null, NoMarketReason.fewTrades);

    final deposit = (request.depositMaxWon ?? 10000000) / 10000;
    // 보증금이 1,000만 원 다르면 월세가 5만 원 다르다고 본다.
    final rents = [
      for (final region in near)
        region.rent + (region.deposit - deposit) * .005,
    ]..sort();
    const gapByType = {'오피스텔': 6, '빌라': 0, '단독·다가구': -4, '아파트': 20};
    final gaps = [for (final type in request.housingTypes) ?gapByType[type]];
    final typeGap = gaps.isEmpty
        ? 0
        : gaps.reduce((a, b) => a + b) / gaps.length;
    final sizeGap = math.max(0, (request.size.min ?? 15) - 15) * .8;
    final middle = (rents[rents.length ~/ 2] + typeGap + sizeGap).round();
    return (math.max(10, middle) * 10000, null);
  }

  /// 고른 집 종류이면서 보증금이 희망 금액 안인 거래 수.
  static int _trades(FakeRegion region, RecommendRequest request) {
    final real = realRegions[region.code];
    if (real == null) return region.trades;
    final types = request.housingTypes;
    final contracts = types.isEmpty
        ? real.priceContracts
        : [for (final type in types) ...real.contractsOf(type)];
    final deposit = request.depositMaxWon;
    return contracts
        .where((c) => deposit == null || c.deposit * 10000 <= deposit)
        .length;
  }

  static int? _sum(List<int?> values) => values.contains(null)
      ? null
      : values.fold<int>(0, (sum, value) => sum + value!);
  static int? _minus(int? value) => value == null ? null : -value;
  static int? _atLeastZero(int? value) =>
      value == null ? null : math.max(0, value);
}
