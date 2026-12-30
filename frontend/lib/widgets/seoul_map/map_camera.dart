import 'dart:math' as math;

import 'package:flutter/widgets.dart';

/// 지도에서 어디를 얼마나 크게 보는지.
class MapCamera extends ChangeNotifier {
  MapCamera({this.maxZoom = 10});

  /// 서울 전체에 여백을 조금 둔 네모.
  static const frame = Rect.fromLTWH(-6, -22, 1012, 849);

  final double maxZoom;
  double zoom = 1;
  Offset center = frame.center;
  Size _size = Size.zero;
  VoidCallback? _waiting;

  Size get size => _size;

  /// 지도 한 칸이 화면에서 몇 픽셀인지.
  double get scale => _base * zoom;
  double get _base => _size.isEmpty
      ? 1
      : math.min(_size.width / frame.width, _size.height / frame.height);

  /// 지금 보는 자리를 그대로 담은 것. 지도 그림 한 장은 이 자리를 기준으로 그린다.
  MapCamera still() => MapCamera(maxZoom: maxZoom)
    ..zoom = zoom
    ..center = center
    .._size = _size;

  /// 화면 크기가 정해져야 맞출 수 있어서, 그 전에 부탁받은 일은 여기에서 한다.
  void resize(Size size) {
    if (size == _size || size.isEmpty) return;
    _size = size;
    _waiting?.call();
    _waiting = null;
  }

  Offset toScreen(Offset spot) =>
      (spot - center) * scale + _size.center(Offset.zero);
  Offset toMap(Offset point) =>
      center + (point - _size.center(Offset.zero)) / scale;

  void showAll() => _move(1, frame.center);

  /// [at](화면 위치)의 자리가 그대로 있도록 키우고 줄인다.
  void zoomBy(double rate, [Offset? at]) {
    final fixed = toMap(at ?? _size.center(Offset.zero));
    final next = (zoom * rate).clamp(1.0, maxZoom);
    _move(next, fixed + (center - fixed) * (zoom / next));
  }

  void pan(Offset delta) => _move(zoom, center - delta / scale);

  /// [box]가 다 보이는 크기.
  double scaleFor(Rect box, EdgeInsets around) => math.min(
    (_size.width - around.horizontal) / box.width,
    (_size.height - around.vertical) / box.height,
  );

  void fit(Rect box, {EdgeInsets around = const EdgeInsets.all(56)}) {
    void apply() =>
        _move((scaleFor(box, around) / _base).clamp(1.0, maxZoom), box.center);
    if (_size.isEmpty) {
      _waiting = apply;
    } else {
      apply();
    }
  }

  /// 아무리 끌어도 지도를 잃어버리지 않게 가운데를 지도 안에 둔다.
  void _move(double nextZoom, Offset nextCenter) {
    zoom = nextZoom;
    center = Offset(
      nextCenter.dx.clamp(frame.left, frame.right),
      nextCenter.dy.clamp(frame.top, frame.bottom),
    );
    notifyListeners();
  }
}
