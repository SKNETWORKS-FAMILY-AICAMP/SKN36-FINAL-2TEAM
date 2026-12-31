import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../app/map_look.dart';
import '../../data/models/recommendation.dart';
import '../../data/models/seoul_map.dart';
import 'map_camera.dart';
import 'map_shapes.dart';

/// 지도에 색칠할 동.
class DongEntry {
  const DongEntry(this.kind, this.note, {this.rank});
  final MapKind kind;

  /// 동을 눌렀을 때 이름 아래에 보여 줄 말.
  final String note;

  /// 추천 순위 번호.
  final int? rank;
}

/// 한 동네를 자세히 볼 때 지도에 더하는 것: 출발 지점과 가는 길.
class MapFocus {
  const MapFocus({
    required this.dong,
    required this.points,
    required this.limit,
    required this.routes,
    required this.pointNo,
    required this.routeIndex,
  });

  /// [SeoulMap.dongs]의 순서.
  final int dong;
  final List<CommutePoint> points;

  /// 희망 통근시간(분).
  final int limit;
  final Map<int, List<CommuteRoute>> routes;
  final int? pointNo;
  final int routeIndex;

  CommutePoint? get point =>
      points.where((point) => point.pointNo == pointNo).firstOrNull;
  List<CommuteRoute> get pointRoutes => routes[pointNo] ?? const [];
}

/// 지도에 놓을 것 한 벌. 동은 [SeoulMap.dongs]의 순서로 가리킨다.
class MapContent {
  const MapContent({
    required this.map,
    required this.entries,
    required this.goal,
    this.focus,
  });

  final SeoulMap map;
  final Map<int, DongEntry> entries;
  final MapSpot goal;
  final MapFocus? focus;

  /// 고른 동네만 들어가는 네모.
  Rect? get dongBox =>
      focus == null ? null : MapShapes.of(map).bounds[focus!.dong];

  /// 동네와 출근지, 그 사이의 길이 모두 들어가는 네모.
  Rect? get goalBox {
    var box = dongBox;
    if (box == null) return null;
    Rect at(double x, double y) => Rect.fromLTWH(x, y, 0, 0);
    box = box
        .expandToInclude(at(goal.x, goal.y))
        .expandToInclude(at(goal.x, goal.y - 12));
    for (final route in focus!.pointRoutes) {
      for (final leg in route.legs) {
        for (final (x, y) in leg.path) {
          box = box!.expandToInclude(at(x, y));
        }
      }
    }
    return box;
  }
}

const goalPadding = EdgeInsets.symmetric(horizontal: 60, vertical: 55);

/// 지금 보는 크기에서 무엇을 어디에 그릴지 정한다. 글자가 서로 겹치지 않게
/// 중요한 것부터 자리를 잡고, 자리가 없으면 그 글자를 뺀다.
class MapScene {
  MapScene(this.content, this.camera, this.picked) {
    _layout();
  }

  final MapContent content;
  final MapCamera camera;

  /// 눌러서 고른 동.
  final int? picked;

  /// 화면에 나온 출발 지점의 누르는 자리.
  final Map<int, List<Rect>> pointAreas = {};

  /// 지도 왼쪽 위에 적는, 지금 보이는 길의 설명.
  String? routeNote;

  final List<void Function(Canvas canvas)> _above = [];
  final List<void Function(Canvas canvas)> _routes = [];
  final List<Rect> _taken = [];

  MapFocus? get _focus => content.focus;
  double get _scale => camera.scale;
  Size get _size => camera.size;

  /// 고른 동이 이 정도로 크게 보일 때만 출발 지점을 펼친다.
  late final bool showsPoints = switch (content.dongBox) {
    null => false,
    final box => _scale * box.longestSide >= 230,
  };
  bool get _isFar => _scale < 1.25;

  bool _isFree(Rect box) => !_taken.any((other) => other.overlaps(box));

  void _layout() {
    final focus = _focus;
    final goal = camera.toScreen(Offset(content.goal.x, content.goal.y));
    _taken.add(
      Rect.fromLTRB(goal.dx - 12, goal.dy - 32, goal.dx + 12, goal.dy),
    );

    final ranks = <(Offset, int, bool)>[
      for (final MapEntry(key: index, :value) in content.entries.entries)
        if (value.rank case final rank?)
          (_dongSpot(index), rank, index == focus?.dong),
    ];
    if (!showsPoints) {
      for (final (spot, _, _) in ranks) {
        _taken.add(Rect.fromCircle(center: spot, radius: 13));
      }
    }

    // 지도 단추와 왼쪽 위 설명이 놓이는 곳.
    _taken.add(
      Rect.fromLTRB(
        _size.width - 60,
        _size.height - 140,
        _size.width,
        _size.height,
      ),
    );
    if (focus != null) _taken.add(const Rect.fromLTWH(0, 0, 230, 46));

    final points = showsPoints
        ? _placePoints(focus!)
        : const <void Function(Canvas)>[];
    final stops = focus == null ? const <String>{} : _placeRoutes(focus);
    if (focus != null) _placeStations(stops);
    if (_isFar) {
      if (_scale >= .42) {
        _placeDistricts([goal, for (final (spot, _, _) in ranks) spot]);
      }
    } else {
      _placeDongNames();
    }
    for (final (spot, rank, isMine) in ranks) {
      if (!(showsPoints && isMine)) {
        _above.add((canvas) => _drawRank(canvas, spot, rank));
      }
    }
    _above
      ..add((canvas) => _drawPin(canvas, goal))
      ..addAll(points);
  }

  Offset _dongSpot(int index) {
    final dong = content.map.dongs[index];
    return camera.toScreen(Offset(dong.x, dong.y));
  }

  // ---- 출발 지점 ----

  List<void Function(Canvas)> _placePoints(MapFocus focus) {
    final spots =
        [
          for (final point in focus.points)
            if (point.x != null && point.y != null && point.minutes != null)
              (point, camera.toScreen(Offset(point.x!, point.y!))),
        ]..sort(
          (a, b) => a.$1.pointNo == focus.pointNo
              ? -1
              : b.$1.pointNo == focus.pointNo
              ? 1
              : 0,
        );
    for (final (_, spot) in spots) {
      _taken.add(Rect.fromCircle(center: spot, radius: 8));
    }
    return [for (final (point, spot) in spots) _placePoint(focus, point, spot)];
  }

  void Function(Canvas) _placePoint(
    MapFocus focus,
    CommutePoint point,
    Offset spot,
  ) {
    const places = [
      Offset(0, -25), Offset(0, 25), Offset(46, 0), Offset(-46, 0), //
      Offset(34, -25), Offset(-34, -25), Offset(34, 25), Offset(-34, 25),
      Offset(0, -40), Offset(0, 40), Offset(46, -38), Offset(-46, 38),
    ];
    Rect boxAt(Offset place) =>
        Rect.fromCenter(center: spot + place, width: 72, height: 30);
    final screen = (Offset.zero & _size).deflate(2);
    final place = places.firstWhere((place) {
      final box = boxAt(place);
      return screen.contains(box.topLeft) &&
          screen.contains(box.bottomRight) &&
          _isFree(box);
    }, orElse: () => places.first);
    final box = boxAt(place);
    _taken.add(box);
    pointAreas[point.pointNo] = [
      box.inflate(6),
      Rect.fromCircle(center: spot, radius: 20),
    ];
    final isOn = point.pointNo == focus.pointNo;
    final color = point.minutes! > focus.limit ? MapLook.late : MapLook.topLine;
    return (canvas) {
      _drawDot(canvas, spot, 6.5, color);
      _drawPill(
        canvas,
        box.deflate(1),
        fill: isOn ? color : MapLook.seam,
        line: isOn ? MapLook.seam : color,
      );
      _Words(
        '${point.letter} ${point.minutes}분',
        13.5,
        FontWeight.w800,
        isOn ? Colors.white : color,
      ).draw(canvas, box.center, halo: false);
    };
  }

  // ---- 가는 길 ----

  /// 길을 그리고, 이름을 적은 정류장을 돌려준다.
  Set<String> _placeRoutes(MapFocus focus) {
    final point = focus.point;
    final routes = focus.pointRoutes;
    if (point == null || routes.isEmpty) return const {};
    final chosen = math.min(focus.routeIndex, routes.length - 1);
    // 지도를 넓게 보면 고른 길 하나, 출근지까지 보면 다른 길까지,
    // 동네를 크게 보면 출발 지점마다 하나씩 보여 준다.
    final isWide =
        !showsPoints &&
        _scale <
            math.min(1.7, camera.scaleFor(content.goalBox!, goalPadding) * .8);
    var others = 0;
    for (final other in focus.points) {
      final list = focus.routes[other.pointNo] ?? const <CommuteRoute>[];
      for (final (index, route) in list.indexed) {
        final isMine = other.pointNo == point.pointNo;
        if (isMine && index == chosen) continue;
        if (isWide || (showsPoints ? isMine || index > 0 : !isMine)) continue;
        others++;
        _drawRoute(other, route, isChosen: false);
      }
    }
    final route = routes[chosen];
    _drawRoute(point, route, isChosen: true);

    final name = chosen == 0 ? '최적경로' : '다른 길 $chosen';
    routeNote = isWide
        ? '${point.letter} 지점 $name'
        : showsPoints
        ? chosen == 0
              ? '출발 지점 ${others + 1}곳의 최적경로'
              : '${point.letter} 지점 $name · 다른 지점 최적경로 $others개'
        : others > 0
        ? '${point.letter} 지점에서 가는 길 ${others + 1}가지'
        : '${point.letter} 지점 $name';

    for (final leg in route.legs) {
      _placeRouteTag(leg);
    }
    final named = <String>{};
    for (final leg in route.legs) {
      for (final (name, spot) in [
        (RouteLeg.stopName(leg.from), leg.path.first),
        (RouteLeg.stopName(leg.to), leg.path.last),
      ]) {
        final at = camera.toScreen(_offset(spot));
        final color = MapLook.line(leg.line, isRail: leg.isRail);
        _above.add(
          (canvas) => _drawDot(canvas, at, 5, MapLook.seam, line: color),
        );
        if (named.contains(name)) continue;
        final words = _Words(name, 12.5, FontWeight.w700, MapLook.text);
        for (final down in const [18.0, -17.0]) {
          final center = at + Offset(0, down);
          if (!_isFree(words.boxAt(center))) continue;
          _taken.add(words.boxAt(center));
          named.add(name);
          _above.add((canvas) => words.draw(canvas, center));
          break;
        }
      }
    }
    return named;
  }

  void _drawRoute(
    CommutePoint point,
    CommuteRoute route, {
    required bool isChosen,
  }) {
    var last = Offset(point.x ?? 0, point.y ?? 0);
    final walks = <(Offset, Offset)>[];
    final legs = <(Path, Color)>[];
    for (final leg in route.legs) {
      walks.add((last, _offset(leg.path.first)));
      final path = Path();
      for (final (index, spot) in leg.path.indexed) {
        final at = camera.toScreen(_offset(spot));
        index == 0 ? path.moveTo(at.dx, at.dy) : path.lineTo(at.dx, at.dy);
      }
      legs.add((
        path,
        isChosen
            ? MapLook.line(leg.line, isRail: leg.isRail)
            : MapLook.otherRoute,
      ));
      last = _offset(leg.path.last);
    }
    walks.add((last, Offset(content.goal.x, content.goal.y)));
    _routes.add((canvas) {
      if (isChosen) {
        for (final (path, _) in legs) {
          canvas.drawPath(path, _line(MapLook.seam, 9));
        }
      }
      final dot = Paint()
        ..color = isChosen ? MapLook.stationLine : MapLook.otherRoute;
      for (final (from, to) in walks) {
        final (a, b) = (camera.toScreen(from), camera.toScreen(to));
        final steps = ((b - a).distance / 7).floor();
        // 걷는 길이 화면 밖으로 길게 나가도 점을 너무 많이 찍지 않는다.
        for (var i = 1; i < math.min(steps, 400); i++) {
          canvas.drawCircle(Offset.lerp(a, b, i / steps)!, 1.6, dot);
        }
      }
      for (final (path, color) in legs) {
        canvas.drawPath(path, _line(color, isChosen ? 5 : 3));
      }
    });
  }

  /// 노선 이름표. 화면에 보이는 부분의 가운데부터 빈자리를 찾는다.
  void _placeRouteTag(RouteLeg leg) {
    final words = _Words(
      leg.label,
      12.5,
      FontWeight.w800,
      MapLook.onLine(leg.isRail ? leg.line : ''),
    );
    final size = Size(words.size.width + 18, 24);
    final screen = (Offset.zero & _size).deflate(4);
    final spots = <Offset>[];
    for (var i = 1; i < leg.path.length; i++) {
      final a = camera.toScreen(_offset(leg.path[i - 1]));
      final b = camera.toScreen(_offset(leg.path[i]));
      final steps = math.min(40, ((b - a).distance / 14).ceil());
      for (var k = 0; k < steps; k++) {
        final at = Offset.lerp(a, b, k / steps)!;
        final box = Rect.fromCenter(center: at, width: size.width, height: 24);
        if (screen.contains(box.topLeft) && screen.contains(box.bottomRight)) {
          spots.add(at);
        }
      }
    }
    final middle = spots.length ~/ 2;
    for (var i = 0; i < spots.length; i++) {
      final index = middle + (i.isEven ? i ~/ 2 : -(i + 1) ~/ 2);
      if (index < 0 || index >= spots.length) continue;
      final box = Rect.fromCenter(
        center: spots[index],
        width: size.width,
        height: 24,
      );
      if (!_isFree(box)) continue;
      _taken.add(box);
      final color = MapLook.line(leg.line, isRail: leg.isRail);
      _above.add((canvas) {
        _drawPill(canvas, box, fill: color, line: MapLook.seam);
        words.draw(canvas, box.center, halo: false);
      });
      return;
    }
  }

  // ---- 역과 이름 ----

  void _placeStations(Set<String> named) {
    if (_scale < 2) return;
    final screen = (Offset.zero & _size).inflate(40);
    final shown = [
      for (final station in content.map.stations)
        if (camera.toScreen(Offset(station.x, station.y)) case final at
            when screen.contains(at))
          (station, at),
    ];
    for (final (_, at) in shown) {
      _taken.add(Rect.fromCircle(center: at, radius: 9));
      _above.add((canvas) => _drawStation(canvas, at, isNear: _scale >= 5));
    }
    for (final (station, at) in shown) {
      if (named.contains(station.name)) continue;
      final words = _Words(
        stationName(station.name),
        12.5,
        FontWeight.w600,
        MapLook.text,
      );
      for (final down in const [18.0, -17.0]) {
        final center = at + Offset(0, down);
        if (!_isFree(words.boxAt(center))) continue;
        _taken.add(words.boxAt(center));
        _above.add((canvas) => words.draw(canvas, center));
        break;
      }
    }
  }

  void _placeDistricts(List<Offset> marks) {
    for (final district in content.map.districts) {
      final words = _Words(district.name, 12, FontWeight.w700, MapLook.text);
      final at = camera.toScreen(Offset(district.x, district.y));
      // 순위 번호나 출근지에 가리면 그 아래로 내린다.
      final under = marks
          .where((m) => (m - at).dx.abs() < 26 && (m - at).dy.abs() < 20)
          .firstOrNull;
      final center = under == null ? at : Offset(at.dx, under.dy + 22);
      if (!_isFree(words.boxAt(center))) continue;
      _taken.add(words.boxAt(center));
      _above.add((canvas) => words.draw(canvas, center));
    }
    final river = _Words('한 강', 12, FontWeight.w600, MapLook.waterText);
    _above.add(
      (canvas) => river.draw(
        canvas,
        camera.toScreen(const Offset(556, 562)),
        halo: false,
      ),
    );
  }

  void _placeDongNames() {
    final screen = (Offset.zero & _size).inflate(30);
    final marked = [
      for (final (index, dong) in content.map.dongs.indexed)
        (index, dong, content.entries[index]?.rank != null || _isGoal(dong)),
    ]..sort((a, b) => (b.$3 ? 1 : 0) - (a.$3 ? 1 : 0));
    for (final (index, dong, isMarked) in marked) {
      final at =
          camera.toScreen(Offset(dong.x, dong.y)) +
          Offset(0, isMarked ? 21 : 0);
      if (!screen.contains(at)) continue;
      final words = _Words(
        dong.name,
        13,
        index == _focus?.dong ? FontWeight.w800 : FontWeight.w700,
        MapLook.text,
      );
      if (!_isFree(words.boxAt(at))) continue;
      _taken.add(words.boxAt(at));
      _above.add((canvas) => words.draw(canvas, at));
    }
  }

  bool _isGoal(MapDong dong) =>
      dong.district == content.goal.district && dong.name == content.goal.dong;

  // ---- 그리기 ----

  /// 또렷하게 그려 두는 자리. 조금 끌어도 흐려지지 않게 화면보다 살짝 넓다.
  Rect get sharpArea => _around(.1);

  /// 흐린 밑그림을 그려 두는 자리. 멀리 끌거나 줄여도 빈 곳이 보이지 않게 한다.
  Rect get wideArea => _around(1);

  Rect _around(double share) => (Offset.zero & _size).inflate(
    math.min(_size.width, _size.height) * share,
  );

  void paint(Canvas canvas, Rect area) {
    final shapes = MapShapes.of(content.map);
    canvas
      ..save()
      ..clipRect(area)
      ..drawColor(MapLook.ground, BlendMode.src)
      ..translate(
        _size.width / 2 - camera.center.dx * _scale,
        _size.height / 2 - camera.center.dy * _scale,
      )
      ..scale(_scale);
    Paint thin(Color color, double width) => _line(color, width / _scale);

    final view = Rect.fromCenter(
      center: camera.center,
      width: area.width / _scale,
      height: area.height / _scale,
    );
    for (final (index, dong) in content.map.dongs.indexed) {
      final shape = shapes.dongs[index];
      if (!shapes.bounds[index].overlaps(view)) continue;
      final kind = content.entries[index]?.kind;
      var color = kind != MapKind.top && _isGoal(dong)
          ? MapLook.goal
          : MapLook.of(kind);
      // 한 동네를 크게 볼 때는 둘레의 동을 흐리게 한다.
      if (showsPoints) {
        color = index == _focus!.dong
            ? MapLook.seam
            : Color.alphaBlend(color.withValues(alpha: .55), MapLook.ground);
      }
      canvas.drawPath(shape, Paint()..color = color);
      if (!_isFar) canvas.drawPath(shape, thin(MapLook.seam, 1.1));
    }
    if (_isFar) canvas.drawPath(shapes.mesh, thin(MapLook.seam, 1.1));
    canvas
      ..drawPath(
        _isFar ? shapes.farGreen : shapes.green,
        Paint()..color = MapLook.green,
      )
      ..drawPath(shapes.water, Paint()..color = MapLook.water)
      ..drawPath(shapes.veil, Paint()..color = MapLook.veil);
    if (!_isFar) canvas.drawPath(shapes.rail, thin(MapLook.rail, 1.6));
    canvas.drawPath(shapes.border, thin(MapLook.border, 1.3));
    for (final MapEntry(key: index, :value) in content.entries.entries) {
      if (value.kind == MapKind.top) {
        canvas.drawPath(shapes.dongs[index], thin(MapLook.topLine, 1.8));
      }
    }
    if (showsPoints) {
      canvas.drawPath(shapes.dongs[_focus!.dong], thin(MapLook.topLine, 3));
    }
    if (picked case final index?) {
      canvas.drawPath(shapes.dongs[index], thin(MapLook.stationLine, 2.6));
    }
    canvas.restore();
    for (final draw in [..._routes, ..._above]) {
      draw(canvas);
    }
  }

  void _drawRank(Canvas canvas, Offset at, int rank) {
    _drawDot(canvas, at, 11.5, MapLook.topLine);
    _Words(
      '$rank',
      14,
      FontWeight.w800,
      Colors.white,
    ).draw(canvas, at, halo: false);
  }

  void _drawPin(Canvas canvas, Offset at) {
    final pin = Path()
      ..moveTo(0, 0)
      ..cubicTo(-5, -9, -16, -17, -16, -28)
      ..arcToPoint(const Offset(16, -28), radius: const Radius.circular(16))
      ..cubicTo(16, -17, 5, -9, 0, 0)
      ..close();
    canvas
      ..save()
      ..translate(at.dx, at.dy)
      ..scale(.68)
      ..drawPath(pin, Paint()..color = MapLook.pin)
      ..drawPath(pin, _line(MapLook.seam, 2.4))
      ..drawCircle(const Offset(0, -28), 6, Paint()..color = MapLook.seam)
      ..restore();
  }

  void _drawStation(Canvas canvas, Offset at, {required bool isNear}) {
    if (!isNear) {
      _drawDot(canvas, at, 4, MapLook.seam, line: MapLook.stationLine);
      return;
    }
    final box = RRect.fromRectAndRadius(
      Rect.fromCircle(center: at, radius: 8),
      const Radius.circular(5),
    );
    final line = _line(MapLook.stationLine, 1.5);
    canvas
      ..drawRRect(box, Paint()..color = MapLook.seam)
      ..drawRRect(box, line)
      ..drawRRect(
        RRect.fromRectAndRadius(
          Rect.fromCenter(center: at, width: 8, height: 7),
          const Radius.circular(1.5),
        ),
        line,
      )
      ..drawLine(at + const Offset(-4, 0), at + const Offset(4, 0), line);
  }
}

Offset _offset((double, double) spot) => Offset(spot.$1, spot.$2);

Paint _line(Color color, double width) => Paint()
  ..color = color
  ..style = PaintingStyle.stroke
  ..strokeWidth = width
  ..strokeJoin = StrokeJoin.round
  ..strokeCap = StrokeCap.round;

void _drawDot(
  Canvas canvas,
  Offset at,
  double radius,
  Color fill, {
  Color line = MapLook.seam,
}) => canvas
  ..drawCircle(at, radius, Paint()..color = fill)
  ..drawCircle(at, radius, _line(line, 2));

void _drawPill(
  Canvas canvas,
  Rect box, {
  required Color fill,
  required Color line,
}) {
  final shape = RRect.fromRectAndRadius(box, Radius.circular(box.height / 2));
  canvas
    ..drawRRect(shape, Paint()..color = fill)
    ..drawRRect(shape, _line(line, 1.5));
}

/// 지도 위의 글자. 같은 글자를 매번 다시 재지 않도록 담아 둔다.
class _Words {
  factory _Words(String text, double size, FontWeight weight, Color color) =>
      _made[(text, size, weight, color)] ??= _Words._(
        text,
        size,
        weight,
        color,
      );

  _Words._(String text, double size, FontWeight weight, Color color)
    : _fill = _painter(
        text,
        TextStyle(fontSize: size, fontWeight: weight, color: color),
      ),
      _halo = _painter(
        text,
        TextStyle(
          fontSize: size,
          fontWeight: weight,
          foreground: _line(MapLook.seam, 3.5),
        ),
      );

  static final _made = <(String, double, FontWeight, Color), _Words>{};

  static TextPainter _painter(String text, TextStyle style) => TextPainter(
    text: TextSpan(
      text: text,
      style: style.copyWith(fontFamily: 'Pretendard', height: 1.2),
    ),
    textDirection: TextDirection.ltr,
  )..layout();

  final TextPainter _fill;
  final TextPainter _halo;

  Size get size => _fill.size;
  Rect boxAt(Offset center) => Rect.fromCenter(
    center: center,
    width: size.width + 4,
    height: size.height,
  );

  void draw(Canvas canvas, Offset center, {bool halo = true}) {
    final at = center - size.center(Offset.zero);
    if (halo) _halo.paint(canvas, at);
    _fill.paint(canvas, at);
  }
}
