import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../ko_text.dart';
import 'map_camera.dart';
import 'map_drag.dart';
import 'map_scene.dart';
import 'map_shapes.dart';

/// 끌어서 옮기고 키워 보는 서울 지도. 추천 챗봇과 마이페이지가 함께 쓴다.
///
/// 그림이라 화면 읽기로는 볼 수 없으므로, 같은 내용을 목록으로도 보여 준다.
class SeoulMapView extends StatefulWidget {
  const SeoulMapView({
    super.key,
    required this.content,
    required this.camera,
    required this.label,
    this.onPoint,
    this.onDong,
    this.isInPage = false,
  });

  final MapContent content;
  final MapCamera camera;

  /// 화면 읽기가 읽을 지도 설명.
  final String label;
  final ValueChanged<int>? onPoint;

  /// 동을 누르면 [SeoulMap.dongs]의 순서를, 고른 것을 풀면 null을 준다.
  final ValueChanged<int?>? onDong;

  /// 넘기는 페이지 안에 있는지. 위아래로 미는 손가락은 페이지에 넘긴다.
  final bool isInPage;

  @override
  State<SeoulMapView> createState() => _SeoulMapViewState();
}

class _SeoulMapViewState extends State<SeoulMapView> {
  final _focus = FocusNode();
  final Map<int, Offset> _fingers = {};
  int? _picked;
  MapScene? _scene;
  ui.Image? _image;

  /// 지도를 화면 해상도에 맞춘 그림 한 장으로 만든다. 움직일 때는 이 그림만 옮긴다.
  void _draw(MapScene scene, double ratio) {
    final area = scene.painted;
    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder)
      ..scale(ratio)
      ..translate(-area.left, -area.top);
    scene.paint(canvas);
    final picture = recorder.endRecording();
    _image?.dispose();
    _image = picture.toImageSync(
      (area.width * ratio).ceil(),
      (area.height * ratio).ceil(),
    );
    picture.dispose();
  }

  /// 지도가 멈춘 뒤 또렷하게 다시 그릴 때까지 기다리는 시간.
  static const _settleDelay = Duration(milliseconds: 140);
  Timer? _settle;
  double _travel = 0;
  bool _wasDrag = false;

  /// 이 손가락으로 지도를 움직여도 되는지.
  bool _isHeld = false;

  /// 페이지를 넘기던 휠이 지도 위를 지나간 때.
  Duration _pageWheelAt = Duration.zero;

  MapCamera get _camera => widget.camera;

  @override
  void initState() {
    super.initState();
    _camera.addListener(_onCamera);
    GestureBinding.instance.pointerRouter.addGlobalRoute(_watchPageWheel);
  }

  @override
  void didUpdateWidget(SeoulMapView old) {
    super.didUpdateWidget(old);
    if (old.content.focus?.dong != widget.content.focus?.dong) _picked = null;
    if (old.camera != widget.camera) {
      old.camera.removeListener(_onCamera);
      _camera.addListener(_onCamera);
    }
    _scene = null;
  }

  @override
  void dispose() {
    GestureBinding.instance.pointerRouter.removeGlobalRoute(_watchPageWheel);
    _camera.removeListener(_onCamera);
    _settle?.cancel();
    _image?.dispose();
    _focus.dispose();
    super.dispose();
  }

  /// 움직이는 동안에는 그려 둔 그림을 옮기고 키우기만 한다. 동 427개와 글자 자리를
  /// 매번 다시 만들면 한 장면에 0.03~0.2초가 걸려 버벅인다.
  void _onCamera() {
    _settle?.cancel();
    _settle = Timer(_settleDelay, () => setState(() => _scene = null));
  }

  /// 그려 둔 그림이 지금 화면을 덮지 못하거나 너무 흐려지면 새로 그린다.
  bool _covers(MapScene scene) {
    final from = scene.camera;
    if (from.size != _camera.size) return false;
    final rate = _camera.scale / from.scale;
    if (rate > 2.2 || rate < .5) return false;
    final view = Rect.fromPoints(
      from.toScreen(_camera.toMap(Offset.zero)),
      from.toScreen(_camera.toMap(_camera.size.bottomRight(Offset.zero))),
    );
    final painted = scene.painted;
    return painted.contains(view.topLeft) && painted.contains(view.bottomRight);
  }

  Matrix4 _shift(MapScene scene) {
    final rate = _camera.scale / scene.camera.scale;
    final at = _camera.toScreen(scene.camera.toMap(Offset.zero));
    return Matrix4.identity()
      ..translateByDouble(at.dx, at.dy, 0, 1)
      ..scaleByDouble(rate, rate, 1, 1);
  }

  void _watchPageWheel(PointerEvent event) {
    if (event is! PointerScrollEvent) return;
    final box = context.findRenderObject() as RenderBox?;
    if (box == null || !box.hasSize) return;
    if (!box.size.contains(box.globalToLocal(event.position))) {
      _pageWheelAt = event.timeStamp;
    }
  }

  /// 페이지를 넘기던 휠은 그대로 넘기고, 잠깐 멈춘 뒤 지도 위에서 돌리면 키운다.
  void _onSignal(PointerSignalEvent event) {
    if (event is! PointerScrollEvent) return;
    if (_pageWheelAt > Duration.zero &&
        event.timeStamp - _pageWheelAt < const Duration(milliseconds: 250)) {
      _pageWheelAt = event.timeStamp;
      return;
    }
    GestureBinding.instance.pointerSignalResolver.register(event, (_) {
      final amount = event.scrollDelta.dy.clamp(-240.0, 240.0);
      _camera.zoomBy(math.exp(-amount * .002), event.localPosition);
    });
  }

  (Offset, double) get _hand {
    final all = _fingers.values.toList();
    return all.length < 2
        ? (all.first, 0)
        : ((all[0] + all[1]) / 2, (all[0] - all[1]).distance);
  }

  void _onDown(PointerDownEvent event) {
    _focus.requestFocus();
    if (_fingers.isEmpty) {
      _travel = 0;
      _wasDrag = false;
      _isHeld = !widget.isInPage || event.kind != PointerDeviceKind.touch;
    }
    _fingers[event.pointer] = event.localPosition;
  }

  void _onMove(PointerMoveEvent event) {
    if (!_fingers.containsKey(event.pointer)) return;
    final (before, beforeFar) = _hand;
    _fingers[event.pointer] = event.localPosition;
    final (after, afterFar) = _hand;
    _travel += (after - before).distance;
    // 살짝 흔들린 것은 누른 것으로 본다.
    _wasDrag |= _travel > 5 || _fingers.length > 1;
    if (!_wasDrag || !_isHeld) return;
    _camera.pan(after - before);
    if (beforeFar > 0 && afterFar > 0) {
      _camera.zoomBy(afterFar / beforeFar, after);
    }
  }

  void _onUp(PointerUpEvent event) {
    // 페이지에 넘긴 손가락은 여기 없다.
    if (_fingers.remove(event.pointer) == null) return;
    if (_fingers.isEmpty && !_wasDrag) _tap(event.localPosition);
  }

  void _tap(Offset at) {
    final scene = MapScene(widget.content, _camera, _picked);
    for (final MapEntry(key: pointNo, value: areas)
        in scene.pointAreas.entries) {
      if (areas.any((area) => area.contains(at))) {
        widget.onPoint?.call(pointNo);
        return;
      }
    }
    final spot = _camera.toMap(at);
    final shapes = MapShapes.of(widget.content.map);
    final index = shapes.dongs.indexWhere((shape) => shape.contains(spot));
    final isKnown = widget.content.entries.containsKey(index) || _isGoal(index);
    // 크게 보는 동은 이름과 지점이 이미 나와 있다.
    final isOpen = scene.showsPoints && index == widget.content.focus?.dong;
    setState(() {
      _picked = !isKnown || isOpen || index == _picked ? null : index;
      _scene = null;
    });
    widget.onDong?.call(_picked);
  }

  bool _isGoal(int index) {
    if (index < 0) return false;
    final dong = widget.content.map.dongs[index];
    final goal = widget.content.goal;
    return dong.district == goal.district && dong.name == goal.dong;
  }

  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    if (event is KeyUpEvent) return KeyEventResult.ignored;
    switch (event.logicalKey) {
      case LogicalKeyboardKey.arrowLeft:
        _camera.pan(const Offset(60, 0));
      case LogicalKeyboardKey.arrowRight:
        _camera.pan(const Offset(-60, 0));
      case LogicalKeyboardKey.arrowUp:
        _camera.pan(const Offset(0, 60));
      case LogicalKeyboardKey.arrowDown:
        _camera.pan(const Offset(0, -60));
      case LogicalKeyboardKey.equal || LogicalKeyboardKey.numpadAdd:
        _camera.zoomBy(1.5);
      case LogicalKeyboardKey.minus || LogicalKeyboardKey.numpadSubtract:
        _camera.zoomBy(1 / 1.5);
      case LogicalKeyboardKey.digit0 || LogicalKeyboardKey.numpad0:
        _camera.showAll();
      default:
        return KeyEventResult.ignored;
    }
    return KeyEventResult.handled;
  }

  @override
  Widget build(BuildContext context) => Semantics(
    container: true,
    label: widget.label,
    child: Focus(
      focusNode: _focus,
      onKeyEvent: _onKey,
      child: ListenableBuilder(
        listenable: _focus,
        builder: (context, child) => Container(
          foregroundDecoration: BoxDecoration(
            borderRadius: BorderRadius.circular(14),
            border: _focus.hasFocus && _isUsingKeys
                ? Border.all(color: AppColors.green, width: 2)
                : Border.all(color: AppColors.line),
          ),
          child: child,
        ),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(14),
          child: LayoutBuilder(
            builder: (context, box) {
              _camera.resize(box.biggest);
              return ListenableBuilder(
                listenable: _camera,
                builder: (context, _) => _buildMap(),
              );
            },
          ),
        ),
      ),
    ),
  );

  bool get _isUsingKeys =>
      FocusManager.instance.highlightMode == FocusHighlightMode.traditional &&
      _fingers.isEmpty;

  Widget _buildMap() {
    var scene = _scene;
    if (scene == null || !_covers(scene)) {
      scene = _scene = MapScene(widget.content, _camera.still(), _picked);
      _draw(scene, MediaQuery.devicePixelRatioOf(context));
    }
    return Stack(
      children: [
        Positioned.fill(
          child: RawGestureDetector(
            // 지도 위에서 끌 때 페이지가 함께 움직이지 않게 한다.
            gestures: {
              EagerGestureRecognizer:
                  GestureRecognizerFactoryWithHandlers<EagerGestureRecognizer>(
                    () => EagerGestureRecognizer(
                      supportedDevices: {
                        for (final kind in PointerDeviceKind.values)
                          if (!widget.isInPage ||
                              kind != PointerDeviceKind.touch)
                            kind,
                      },
                    ),
                    (_) {},
                  ),
              if (widget.isInPage)
                MapDragRecognizer:
                    GestureRecognizerFactoryWithHandlers<MapDragRecognizer>(
                      MapDragRecognizer.new,
                      (drag) => drag
                        ..onHeld = (() => _isHeld = true)
                        ..onLost = _fingers.remove,
                    ),
            },
            child: Listener(
              onPointerDown: _onDown,
              onPointerMove: _onMove,
              onPointerUp: _onUp,
              onPointerCancel: (event) => _fingers.remove(event.pointer),
              onPointerSignal: _onSignal,
              child: MouseRegion(
                cursor: SystemMouseCursors.grab,
                child: ClipRect(
                  child: Transform(
                    transform: _shift(scene),
                    child: RepaintBoundary(
                      child: CustomPaint(
                        painter: _MapPainter(_image!, scene.painted),
                        child: const SizedBox.expand(),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
        if (scene.routeNote case final note?)
          Positioned(
            left: 12,
            top: 10,
            child: _Bubble(child: Text(note, style: _noteStyle)),
          ),
        if (_picked case final index?) _tip(index),
        Positioned(right: 10, bottom: 10, child: _ZoomButtons(camera: _camera)),
      ],
    );
  }

  Widget _tip(int index) {
    final dong = widget.content.map.dongs[index];
    final at = _camera.toScreen(Offset(dong.x, dong.y));
    final note =
        widget.content.entries[index]?.note ??
        '출근하는 곳(${widget.content.goal.name})이 있는 동이에요';
    return Positioned(
      left: (at.dx - 95).clamp(6.0, math.max(6.0, _camera.size.width - 196)),
      top: (at.dy + 16).clamp(6.0, math.max(6.0, _camera.size.height - 76)),
      width: 190,
      child: IgnorePointer(
        child: Semantics(
          liveRegion: true,
          child: _Bubble(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('${dong.name} · ${dong.district}', style: _noteStyle),
                KoText(
                  note,
                  style: const TextStyle(fontSize: 12.5, height: 1.4),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

const _noteStyle = TextStyle(
  fontSize: 13,
  height: 1.4,
  fontWeight: FontWeight.w700,
  color: AppColors.ink,
);

class _MapPainter extends CustomPainter {
  const _MapPainter(this.image, this.area);
  final ui.Image image;
  final Rect area;

  @override
  void paint(Canvas canvas, Size size) => canvas.drawImageRect(
    image,
    Offset.zero & Size(image.width.toDouble(), image.height.toDouble()),
    area,
    Paint()..filterQuality = FilterQuality.medium,
  );

  @override
  bool shouldRepaint(_MapPainter old) => image != old.image;
}

class _Bubble extends StatelessWidget {
  const _Bubble({required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
    decoration: BoxDecoration(
      color: AppColors.paper,
      border: Border.all(color: AppColors.line),
      borderRadius: BorderRadius.circular(16),
    ),
    child: child,
  );
}

class _ZoomButtons extends StatelessWidget {
  const _ZoomButtons({required this.camera});
  final MapCamera camera;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    Widget button(String label, Widget child, VoidCallback? onPressed) =>
        Tooltip(
          message: label,
          excludeFromSemantics: true,
          child: Semantics(
            label: label,
            child: TextButton(
              onPressed: onPressed,
              style: TextButton.styleFrom(
                minimumSize: const Size(44, 40),
                padding: EdgeInsets.zero,
                shape: const RoundedRectangleBorder(),
              ),
              child: ExcludeSemantics(child: child),
            ),
          ),
        );
    final plus = button(
      '지도 키우기',
      const Icon(Icons.add, size: 19),
      camera.zoom >= camera.maxZoom ? null : () => camera.zoomBy(1.5),
    );
    final minus = button(
      '지도 줄이기',
      const Icon(Icons.remove, size: 19),
      camera.zoom <= 1 ? null : () => camera.zoomBy(1 / 1.5),
    );
    final all = button(
      '서울 전체 보기',
      const Text('전체', style: TextStyle(fontSize: 13)),
      camera.showAll,
    );
    return Material(
      color: AppColors.paper,
      elevation: 1,
      borderRadius: BorderRadius.circular(4),
      clipBehavior: Clip.antiAlias,
      child: isMobile
          ? SizedBox(
              height: 40,
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  plus,
                  const VerticalDivider(width: 1, color: AppColors.line),
                  minus,
                  const VerticalDivider(width: 1, color: AppColors.line),
                  all,
                ],
              ),
            )
          : SizedBox(
              width: 44,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  plus,
                  const Divider(color: AppColors.line),
                  minus,
                  const Divider(color: AppColors.line),
                  all,
                ],
              ),
            ),
    );
  }
}
