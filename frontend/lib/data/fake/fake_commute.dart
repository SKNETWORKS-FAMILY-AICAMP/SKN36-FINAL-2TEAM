import 'dart:math' as math;

import 'fake_regions.dart';
import 'real_regions.dart';

/// 동마다 평균 통근시간(분). 길을 찾지 못한 동은 null이다.
///
/// 실제 자료가 있는 세 동은 계산해 둔 평균을 쓰고, 나머지는 가상이다.
/// 숫자 묶음은 그대로 두고, 출근하는 곳에서 가까운 동이 짧은 시간을 갖도록 나누기만 한다.
Map<String, double?> fakeCommuteMinutes(String? destination) {
  final spot = fakePlaceSpots[destination] ?? fakePlaceSpots['강남역']!;
  final minutes = {
    for (final r in fakeRegions)
      r.code:
          realRegions[r.code]?.commuteTo(destination).$1 ??
          r.minutes?.toDouble(),
  };
  // 강남역은 처음 여섯 동의 시간을 그대로 두고 나머지만 나눈다.
  final keepsFirst = destination == null || destination == '강남역';
  final pool = [
    for (final region in fakeRegions.skip(keepsFirst ? 6 : 0))
      if (region.minutes != null && !realRegions.containsKey(region.code))
        region,
  ];
  double distance(FakeRegion region) => math.sqrt(
    math.pow(region.x - spot.$3, 2) + math.pow(region.y - spot.$4, 2),
  );
  final times = [for (final region in pool) region.minutes!]..sort();
  final near = [...pool]..sort((a, b) => distance(a).compareTo(distance(b)));
  for (final (index, region) in near.indexed) {
    minutes[region.code] = times[index].toDouble();
  }
  return minutes;
}
