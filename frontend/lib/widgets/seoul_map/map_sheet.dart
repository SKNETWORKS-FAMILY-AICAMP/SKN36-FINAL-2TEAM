import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/widgets.dart';

import 'map_camera.dart';
import 'map_scene.dart';

/// 미리 그려 둔 지도 그림. 지도를 움직이는 동안에는 이 그림만 옮기고 키운다.
///
/// 흐리고 넓은 밑그림 위에 또렷한 그림을 겹친다. 또렷한 그림 밖으로 끌어도 밑그림이
/// 보이므로, 움직이는 도중에 다시 그리지 않아도 된다.
class MapSheet {
  MapSheet(this.scene);

  final MapScene scene;
  final List<(ui.Image, Rect)> _pieces = [];

  /// 밑그림 해상도. 움직일 때만 잠깐 보여서 화면보다 낮아도 된다.
  static const _wideRatio = 1.0;

  /// 한 조각의 가로세로 최대 픽셀. 조각이 크면 만드는 동안 화면이 멈춘다.
  static const _pieceSize = 900.0;

  /// 조각 사이에 틈이 보이지 않도록 겹치는 픽셀.
  static const _overlap = 2.0;

  void drawWide() {
    for (final draw in _steps(scene.wideArea, _wideRatio)) {
      draw();
    }
  }

  /// 한 장면에 하나씩 나누어 할 일. 밑그림이 먼저다.
  Iterable<VoidCallback> steps(double ratio) sync* {
    yield* _steps(scene.wideArea, math.min(_wideRatio, ratio));
    yield* _steps(scene.sharpArea, ratio);
  }

  Iterable<VoidCallback> _steps(Rect area, double ratio) sync* {
    final recorder = ui.PictureRecorder();
    scene.paint(Canvas(recorder), area);
    final picture = recorder.endRecording();
    final columns = (area.width * ratio / _pieceSize).ceil();
    final rows = (area.height * ratio / _pieceSize).ceil();
    final (width, height) = (area.width / columns, area.height / rows);
    for (var row = 0; row < rows; row++) {
      for (var column = 0; column < columns; column++) {
        yield () => _addPiece(
          picture,
          Rect.fromLTWH(
            area.left + width * column,
            area.top + height * row,
            width + _overlap / ratio,
            height + _overlap / ratio,
          ),
          ratio,
        );
      }
    }
    picture.dispose();
  }

  void _addPiece(ui.Picture picture, Rect area, double ratio) {
    final (width, height) = (
      (area.width * ratio).ceil(),
      (area.height * ratio).ceil(),
    );
    final recorder = ui.PictureRecorder();
    Canvas(recorder)
      ..scale(ratio)
      ..translate(-area.left, -area.top)
      ..drawPicture(picture);
    final piece = recorder.endRecording();
    _pieces.add((
      piece.toImageSync(width, height),
      area.topLeft & Size(width / ratio, height / ratio),
    ));
    piece.dispose();
  }

  /// 그려 둔 그림이 [camera]의 화면을 덮는지. 너무 키워 흐려져도 덮지 못한 것으로 본다.
  bool covers(MapCamera camera) {
    final from = scene.camera;
    if (from.size != camera.size) return false;
    if (camera.scale / from.scale > 3) return false;
    final view = Rect.fromPoints(
      from.toScreen(camera.toMap(Offset.zero)),
      from.toScreen(camera.toMap(camera.size.bottomRight(Offset.zero))),
    );
    final area = scene.wideArea;
    return area.contains(view.topLeft) && area.contains(view.bottomRight);
  }

  Matrix4 shiftTo(MapCamera camera) {
    final rate = camera.scale / scene.camera.scale;
    final at = camera.toScreen(scene.camera.toMap(Offset.zero));
    return Matrix4.identity()
      ..translateByDouble(at.dx, at.dy, 0, 1)
      ..scaleByDouble(rate, rate, 1, 1);
  }

  void paint(Canvas canvas) {
    for (final (image, area) in _pieces) {
      canvas.drawImageRect(
        image,
        Offset.zero & Size(image.width.toDouble(), image.height.toDouble()),
        area,
        Paint()..filterQuality = FilterQuality.medium,
      );
    }
  }

  void dispose() {
    for (final (image, _) in _pieces) {
      image.dispose();
    }
  }
}
