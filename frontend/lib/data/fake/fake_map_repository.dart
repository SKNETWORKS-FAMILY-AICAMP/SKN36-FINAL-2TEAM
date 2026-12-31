import 'dart:convert';

import 'package:flutter/services.dart';

import '../models/seoul_map.dart';
import '../repositories.dart';

/// 앱에 담은 지도 그림과, 미리 계산해 둔 가는 길을 읽는다.
/// 지도와 가는 길은 실제 자료로 만들었고 출발 지점과 시간은 가상 값이다.
class FakeMapRepository implements MapRepository {
  Future<SeoulMap>? _map;
  Future<_Routes>? _routes;
  Map<String, dynamic> _places = const {};

  @override
  Future<SeoulMap> seoul() => _map ??= _loadMap();

  @override
  Future<MapSpot> spotOf(String destination) async {
    await seoul();
    final name = _places.containsKey(destination) ? destination : '강남역';
    final [district, dong, x, y] = _places[name] as List;
    return MapSpot(
      destination,
      district as String,
      dong as String,
      _double(x),
      _double(y),
    );
  }

  @override
  Future<Map<int, List<CommuteRoute>>> routes(
    String admCode,
    String destination,
  ) async => (await (_routes ??= _loadRoutes())).find(admCode, destination);

  Future<SeoulMap> _loadMap() async {
    final [dongs, base, stations] = await Future.wait([
      _readJson('assets/map/seoul_dongs.json'),
      _readJson('assets/map/seoul_base.json'),
      _readJson('assets/map/seoul_stations.json'),
    ]);
    _places = dongs['places'] as Map<String, dynamic>;
    return SeoulMap(
      height: _double(dongs['height']),
      border: dongs['line'] as String,
      dongs: [
        for (final [district, name, outline, x, y] in _rows(dongs['dongs']))
          MapDong(
            district as String,
            name as String,
            outline as String,
            _double(x),
            _double(y),
          ),
      ],
      districts: [
        for (final [name, x, y] in _rows(dongs['districts']))
          MapLabel(name as String, _double(x), _double(y)),
      ],
      stations: [
        for (final [name, x, y, lines] in _rows(stations))
          MapStation(name as String, _double(x), _double(y), lines as String),
      ],
      water: base['water'] as String,
      green: base['green'] as String,
      farGreen: base['far'] as String,
      mesh: base['mesh'] as String,
      veil: base['veil'] as String,
      rail: base['rail'] as String,
    );
  }

  Future<_Routes> _loadRoutes() async => _Routes(
    await _readJson('assets/map/sample_routes.json') as Map<String, dynamic>,
  );
}

/// 큰 글자 파일은 `loadString`이 다른 isolate를 써서 테스트가 멈춘다.
Future<dynamic> _readJson(String path) async =>
    jsonDecode(utf8.decode((await rootBundle.load(path)).buffer.asUint8List()));

double _double(Object? value) => (value as num).toDouble();
Iterable<List<dynamic>> _rows(Object? value) =>
    (value as List).cast<List<dynamic>>();

/// 가는 길 자료. 같은 구간을 여러 길이 함께 써서 번호로 이어 두었다.
class _Routes {
  _Routes(this._data);
  final Map<String, dynamic> _data;

  Map<int, List<CommuteRoute>> find(String admCode, String destination) {
    final places = _data['goals'] as List;
    final place = places.contains(destination) ? destination : '강남역';
    final region = (_data['r'] as Map)[admCode] as Map?;
    if (region == null) return const {};
    final byPoint = (region['g'] as List)[places.indexOf(place)] as List;
    return {
      for (final (index, routes) in byPoint.indexed)
        index + 1: [
          for (final [int minutes, ...legs] in _rows(routes))
            CommuteRoute(
              extraMinutes: minutes - ((routes as List).first[0] as int),
              legs: [for (final id in legs) _leg(id as int)],
            ),
        ],
    };
  }

  RouteLeg _leg(int id) {
    final [line, rail, from, to, runs] = (_data['segs'] as List)[id] as List;
    final path = <(double, double)>[];
    for (var i = 0; i < (runs as List).length; i += 2) {
      for (var k = 0; k < (runs[i + 1] as int); k++) {
        path.addAll(_stretch((runs[i] as int) + k));
      }
    }
    final names = _data['names'] as List;
    return RouteLeg(
      line: (_data['lines'] as List)[line as int] as String,
      isRail: rail == 1,
      from: names[from as int] as String,
      to: names[to as int] as String,
      path: path,
    );
  }

  /// 두 정류장 사이. 첫 점만 좌표이고 나머지는 앞 점에서 움직인 만큼이다.
  /// 움직임이 없는 구간은 좌표 뒤에 빈칸이 남아 있어 떼고 읽는다.
  Iterable<(double, double)> _stretch(int index) sync* {
    final numbers = ((_data['pairs'] as List)[index] as String)
        .trim()
        .split(' ')
        .map(int.parse)
        .toList();
    var (x, y) = (0, 0);
    for (var i = 0; i + 1 < numbers.length; i += 2) {
      x += numbers[i];
      y += numbers[i + 1];
      yield (x / 10, y / 10);
    }
  }
}
