import 'dart:math' as math;

import 'fake_regions.dart';
import 'real_regions.dart';

/// 동마다 주거비 점수와 시세에 쓰는 월세 계약. 실제 자료가 없는 동은 가짜로 만든다.
///
/// 대표 보증금과 월세(가운데 값), 예산에 맞는 비율, 거래 수를 모두 이 목록에서 세어야
/// 서로 어긋나지 않고, 예산을 바꾸면 모든 동의 비율이 같은 규칙으로 바뀐다.
List<RentContract> contractsOf(FakeRegion region) => _contracts[region.code] ??=
    realRegions[region.code]?.priceContracts ??
    _makeContracts(region, fakeRegions.indexOf(region));

final _contracts = <String, List<RentContract>>{};

/// 가운데 값. 계약이 짝수면 가운데 둘의 평균이다.
double middleOf(Iterable<int> values) {
  final sorted = values.toList()..sort();
  final last = sorted.length - 1;
  return (sorted[last ~/ 2] + sorted[(last + 1) ~/ 2]) / 2;
}

/// 보여 주기용 예시 조건의 월세. 보증금은 1,000만 원이다.
const _exampleRent = 70;

/// [FakeRegion.housing]을 예시 조건(1,000만 원에 월세 70만 원)에 맞는 비율로 보고
/// 거기에 맞게 계약을 정한다.
List<RentContract> _makeContracts(FakeRegion region, int index) {
  final total = region.wideTrades;
  final isCostly = region.deposit == 2000 && region.housing < 48;
  final over = isCostly ? .53 : (1 - region.housing / 100) * .5;
  final low = switch (region.deposit) {
    500 => .56,
    _ when isCostly => .2,
    _ => .3,
  };
  int depositAt(double share) {
    if (share < low * .25) return 300;
    if (share < low) return 500;
    if (share < 1 - over) return 1000;
    if (!isCostly && share <= 1 - over * .7) return 1500;
    return share > 1 - over * .15 ? 3000 : 2000;
  }

  final order = [for (var i = 0; i < total; i++) i]
    ..sort((a, b) {
      int key(int item) => (item * 719 + index * 31) % 1009;
      return key(a).compareTo(key(b));
    });
  final goal = (total * region.housing / 100).round();

  // 가장 싼 계약과 비싼 계약의 차이를 바꿔 보며, 비율은 목표에 맞고 가운데 월세는
  // 정해 둔 값에 가까운 목록을 고른다.
  var best = <RentContract>[];
  var bestCost = double.infinity;
  for (final spread in const [12, 15, 18, 22, 26]) {
    final base = [
      for (final (item, rank) in order.indexed)
        () {
          final deposit = depositAt((item + .5) / total);
          final far = (rank + .5) / total - .5;
          final rent =
              spread * far * (1 + 1.2 * far.abs()) - (deposit - 1000) * .004;
          return (deposit: deposit, rent: rent.round());
        }(),
    ];
    final affordable = [
      for (final item in base)
        if (item.deposit <= 1000) item.rent,
    ]..sort();
    final shift =
        _exampleRent - affordable[math.min(goal, affordable.length) - 1];
    for (final add in [shift, shift - 1]) {
      final list = [
        for (final item in base)
          (deposit: item.deposit, rent: math.max(15, item.rent + add)),
      ];
      final fitting = list
          .where((item) => item.deposit <= 1000 && item.rent <= _exampleRent)
          .length;
      final cost =
          (fitting - goal).abs() * 4 +
          (middleOf(list.map((item) => item.rent)) - region.rent).abs();
      if (cost < bestCost) (best, bestCost) = (list, cost);
    }
  }
  return best;
}
