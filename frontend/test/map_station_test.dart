import 'dart:math' as math;

import 'package:escapehome/data/fake/fake_map_repository.dart';
import 'package:escapehome/data/models/seoul_map.dart';
import 'package:flutter_test/flutter_test.dart';

/// 역 자리와 지하철 길이 이만큼 넘게 어긋나면 한 정거장쯤 밀린 것이다.
/// 큰 환승역은 노선마다 승강장이 떨어져 있어 0으로 둘 수 없다.
const _maxGap = 17.0;

/// 가는 길 자료에서 도봉역과 도봉산역의 자리가 서로 바뀌어 있어 견줄 수 없다.
const _wrongInRoutes = {'도봉역'};

String _plain(String name) =>
    stationName(name.replaceAll(RegExp(r'\(.*?\)'), ''));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late FakeMapRepository repository;
  late Map<String, MapStation> stations;

  setUpAll(() async {
    repository = FakeMapRepository();
    stations = {
      for (final station in (await repository.seoul()).stations)
        _plain(station.name): station,
    };
  });

  test('빠졌던 연신내역이 있고 서울 밖의 오목천역은 없다', () {
    expect(stations['연신내역']?.lines, '3·6호선, GTX-A');
    expect(stations, isNot(contains('오목천역')));
  });

  test('위도와 경도가 바뀌어 빠졌던 노선이 들어 있다', () {
    expect(stations['서울역']?.lines, contains('GTX-A'));
    expect(stations['김포공항역']?.lines, contains('서해선'));
  });

  test('움직임이 없는 구간이 섞인 길도 읽는다', () async {
    for (final (dong, goal) in [('dogok', '삼성역'), ('sadang', '시청역')]) {
      expect(await repository.routes(dong, goal), isNotEmpty);
    }
  });

  test('역 자리가 지하철 길에서 벗어나지 않는다', () async {
    final gaps = <String, double>{};
    void compare(String name, (double, double) end) {
      final station = stations[_plain(name)];
      if (station == null || _wrongInRoutes.contains(_plain(name))) return;
      final gap = math.sqrt(
        math.pow(station.x - end.$1, 2) + math.pow(station.y - end.$2, 2),
      );
      gaps[station.name] = math.max(gap, gaps[station.name] ?? 0);
    }

    for (final dong in ['sinnae', 'sadang', 'hwayang', 'gayang', 'gangil']) {
      for (final goal in ['강남역', '합정역', '시청역', '잠실역', '마곡역']) {
        for (final routes in (await repository.routes(dong, goal)).values) {
          for (final leg in routes.expand((route) => route.legs)) {
            if (!leg.isRail) continue;
            compare(leg.from, leg.path.first);
            compare(leg.to, leg.path.last);
          }
        }
      }
    }

    expect(gaps, contains('합정'));
    expect({
      for (final MapEntry(key: name, value: gap) in gaps.entries)
        if (gap > _maxGap) name: gap,
    }, isEmpty);
  });
}
