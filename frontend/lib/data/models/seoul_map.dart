/// 서울 지도 그림. 좌표는 지도 안에서만 쓰는 칸이고 한 칸이 약 37m다.
///
/// 경계선은 앱이 갖고 있고, 서버에서는 동 이름과 통근시간만 받는다.
/// 선은 `M x y l dx dy …` 글자이고 숫자는 좌표의 10배다.
class SeoulMap {
  const SeoulMap({
    required this.height,
    required this.dongs,
    required this.border,
    required this.districts,
    required this.stations,
    required this.water,
    required this.green,
    required this.farGreen,
    required this.mesh,
    required this.veil,
    required this.rail,
  });

  static const width = 1000.0;

  final double height;
  final List<MapDong> dongs;

  /// 구 경계.
  final String border;
  final List<MapLabel> districts;
  final List<MapStation> stations;
  final String water;
  final String green;

  /// 멀리서 볼 때 쓰는 큰 산과 공원.
  final String farGreen;

  /// 멀리서 볼 때 쓰는 동 경계선.
  final String mesh;

  /// 서울 밖을 흐리게 덮는 모양.
  final String veil;
  final String rail;

  int indexOf(String district, String name) =>
      dongs.indexWhere((d) => d.district == district && d.name == name);
}

class MapDong {
  const MapDong(this.district, this.name, this.outline, this.x, this.y);
  final String district;
  final String name;
  final String outline;

  /// 이름을 적는 가운데 자리.
  final double x;
  final double y;
}

class MapLabel {
  const MapLabel(this.name, this.x, this.y);
  final String name;
  final double x;
  final double y;
}

class MapStation {
  const MapStation(this.name, this.x, this.y, this._lines);
  final String name;
  final double x;
  final double y;
  final String _lines;

  /// '2·신분당선' → '2호선, 신분당선'
  String get lines {
    final all = _lines.split('·');
    final numbers = all.where((line) => int.tryParse(line) != null);
    return [
      if (numbers.isNotEmpty) '${numbers.join('·')}호선',
      ...all.where((line) => int.tryParse(line) == null),
    ].join(', ');
  }
}

String stationName(String name) => name.endsWith('역') ? name : '$name역';

/// 출근하는 곳의 자리.
class MapSpot {
  const MapSpot(this.name, this.district, this.dong, this.x, this.y);
  final String name;
  final String district;
  final String dong;
  final double x;
  final double y;
}

/// 출발 지점에서 출근지까지 가는 길 하나.
class CommuteRoute {
  const CommuteRoute({required this.extraMinutes, required this.legs});

  /// 가장 좋은 길보다 몇 분 더 걸리는지. 가장 좋은 길은 0이다.
  final int extraMinutes;

  /// 비어 있으면 걸어서 가는 길이다.
  final List<RouteLeg> legs;
}

/// 갈아타지 않고 가는 구간.
class RouteLeg {
  const RouteLeg({
    required this.line,
    required this.isRail,
    required this.from,
    required this.to,
    required this.path,
  });

  final String line;
  final bool isRail;
  final String from;
  final String to;

  /// 지나는 자리(지도 좌표).
  final List<(double, double)> path;

  /// '146' → '146번 버스', '관악08' → '관악08 버스'
  String get label => isRail
      ? line
      : RegExp(r'^\d+(-\d+)?$').hasMatch(line)
      ? '$line번 버스'
      : '$line 버스';

  /// 정류장 이름은 '신림사거리.신림역'처럼 길어서 앞부분만 보여 준다.
  static String stopName(String name) => name.split('.').first;
}
