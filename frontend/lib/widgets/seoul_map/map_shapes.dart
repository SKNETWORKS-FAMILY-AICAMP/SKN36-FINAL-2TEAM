import 'dart:ui';

import '../../data/models/seoul_map.dart';

/// 지도 글자를 그릴 수 있는 모양으로 바꾼 것. 한 번만 만들고 계속 쓴다.
class MapShapes {
  MapShapes._(this._map);

  static final _made = Expando<MapShapes>();
  factory MapShapes.of(SeoulMap map) => _made[map] ??= MapShapes._(map);

  final SeoulMap _map;

  // 크게 볼 때만 쓰는 모양이 있어서, 처음 필요할 때 만든다.
  late final List<Path> dongs = [
    for (final dong in _map.dongs) parseMapLine(dong.outline),
  ];
  late final List<Rect> bounds = [for (final dong in dongs) dong.getBounds()];
  late final Path border = parseMapLine(_map.border);
  late final Path water = parseMapLine(_map.water);
  late final Path green = parseMapLine(_map.green);
  late final Path farGreen = parseMapLine(_map.farGreen);
  late final Path mesh = parseMapLine(_map.mesh);
  late final Path veil = parseMapLine(_map.veil)
    ..fillType = PathFillType.evenOdd;
  late final Path rail = parseMapLine(_map.rail);
}

/// `M x y l dx dy …z` 글자를 읽는다. 숫자는 좌표의 10배다.
Path parseMapLine(String line) {
  final path = Path();
  final numbers = <int>[];
  var isMove = true;
  var start = 0;

  void flush(int end) {
    if (end > start) numbers.add(int.parse(line.substring(start, end)));
    start = end + 1;
  }

  void draw() {
    for (var i = 0; i + 1 < numbers.length; i += 2) {
      final (x, y) = (numbers[i] / 10, numbers[i + 1] / 10);
      isMove ? path.moveTo(x, y) : path.relativeLineTo(x, y);
    }
    numbers.clear();
  }

  for (var i = 0; i < line.length; i++) {
    switch (line.codeUnitAt(i)) {
      case 0x20: // 빈칸
        flush(i);
      case 0x4D: // M
        flush(i);
        draw();
        isMove = true;
      case 0x6C: // l
        flush(i);
        draw();
        isMove = false;
      case 0x7A: // z
        flush(i);
        draw();
        path.close();
    }
  }
  flush(line.length);
  draw();
  return path;
}
