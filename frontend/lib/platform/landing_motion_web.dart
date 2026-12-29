import 'dart:async';
import 'dart:convert';
import 'dart:js_interop';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:material_ui/material_ui.dart';

import 'snow_flake.dart';

// 웹의 Flutter는 눈송이 하나만 움직여도 화면 전체를 다시 그린다. 4K 화면에서는
// 한 번에 0.08초쯤 걸려 눈도 뒤의 영상도 끊기므로, 웹에서는 계속 움직이는 것만
// 브라우저가 직접 움직이게 하고 Flutter 화면은 가만히 둔다.

/// 랜딩에 내리는 눈. 누르는 것을 막지 않는다.
class Snowfall extends StatefulWidget {
  const Snowfall({
    super.key,
    required this.isRunning,
    required this.count,
    required this.color,
  });

  final bool isRunning;
  final int count;
  final Color color;

  @override
  State<Snowfall> createState() => _SnowfallState();
}

class _SnowfallState extends State<Snowfall> {
  /// 화면이 오래 멈췄다 돌아와도 눈이 한꺼번에 건너뛰지 않게 하는 한도(초).
  static const _longestStep = 0.1;

  late List<Flake> _flakes = Flake.make(widget.count);
  late final JSFunction _onFrame = _step.toJS;
  _Canvas? _canvas;
  Size _size = Size.zero;
  double _time = 0;
  double? _before;
  int? _frame;

  @override
  void didUpdateWidget(Snowfall oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.count != oldWidget.count) _flakes = Flake.make(widget.count);
    _update();
  }

  @override
  void dispose() {
    _stop();
    super.dispose();
  }

  /// 멈춰 있어도 크기나 색이 바뀌면 한 번은 다시 그린다.
  void _update() {
    if (_canvas == null) return;
    _draw();
    if (widget.isRunning) {
      _frame ??= _requestAnimationFrame(_onFrame);
    } else {
      _stop();
    }
  }

  void _stop() {
    if (_frame case final frame?) _cancelAnimationFrame(frame);
    _frame = null;
    _before = null;
  }

  void _step(double milliseconds) {
    final now = milliseconds / 1000;
    _time += (now - (_before ?? now)).clamp(0, _longestStep);
    _before = now;
    _draw();
    _frame = _requestAnimationFrame(_onFrame);
  }

  void _draw() {
    final canvas = _canvas!;
    final (width, height) = (_size.width.ceil(), _size.height.ceil());
    // 크기를 넣으면 그림이 지워지고 새로 준비되므로 바뀔 때만 넣는다.
    if (canvas.width != width) canvas.width = width;
    if (canvas.height != height) canvas.height = height;
    final brush = canvas.getContext('2d')
      ..clearRect(0, 0, width, height)
      ..fillStyle = _css(widget.color, 0.6)
      ..strokeStyle = _css(widget.color, 0.7)
      ..lineWidth = 1.7
      ..lineCap = 'round';
    for (final flake in _flakes) {
      final at = flake.at(_time, _size);
      brush.beginPath();
      if (!flake.isCrystal) {
        brush
          ..arc(at.dx, at.dy, flake.radius, 0, 6.3)
          ..fill();
        continue;
      }
      brush
        ..save()
        ..translate(at.dx, at.dy)
        ..rotate(_time * 0.5 + flake.phase);
      for (final (from, to) in Flake.crystalLines) {
        brush
          ..moveTo(from.dx, from.dy)
          ..lineTo(to.dx, to.dy);
      }
      brush
        ..stroke()
        ..restore();
    }
  }

  static String _css(Color color, double alpha) {
    int part(double value) => (value * 255).round();
    return 'rgba(${part(color.r)},${part(color.g)},${part(color.b)},$alpha)';
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      if (constraints.biggest != _size) {
        _size = constraints.biggest;
        _update();
      }
      return _BrowserView(
        tagName: 'canvas',
        onCreated: (element) {
          _canvas = element as _Canvas;
          _update();
        },
      );
    },
  );
}

/// 자식을 아주 조금 위로 띄웠다 내린다. 자식을 사진으로 찍어 브라우저에 맡기므로
/// 크기 말고는 모습이 바뀌지 않는 것만 넣는다.
class Floating extends StatefulWidget {
  const Floating({
    super.key,
    required this.isRunning,
    this.delay = 0,
    this.height = 7,
    this.isVisible = true,
    this.hiddenDrop = 0,
    required this.child,
  });

  final bool isRunning;

  /// 여러 개가 한꺼번에 움직이지 않게 어긋나는 시간(초).
  final double delay;

  /// 떠오르는 높이.
  final double height;

  /// false면 자리는 그대로 두고 서서히 감춘다.
  final bool isVisible;

  /// 감출 때 아래로 내려가는 거리. 자식 높이에 대한 비율이다.
  final double hiddenDrop;
  final Widget child;

  @override
  State<Floating> createState() => _FloatingState();
}

class _FloatingState extends State<Floating> {
  /// 말풍선의 꼬리와 그림자까지 사진에 담기게 두르는 여백.
  static const _margin = 24.0;

  static const _outside = 10000.0;

  /// 창 크기를 바꾸는 동안 계속 찍지 않게 기다리는 시간.
  static const _settle = Duration(milliseconds: 200);

  final _boundary = GlobalKey();
  Timer? _timer;
  _Element? _image;
  _Animation? _motion;

  /// 사진을 찍었을 때의 크기와 화면 배율. 달라지면 다시 찍는다.
  (Size, double)? _taken;
  String? _picture;

  /// 브라우저가 사진을 띄웠는지. 그 전에는 Flutter가 그린 것을 보인다.
  bool _isReady = false;

  @override
  void didUpdateWidget(Floating oldWidget) {
    super.didUpdateWidget(oldWidget);
    _update();
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _check(double ratio) {
    if (!mounted || !widget.isRunning) return;
    final now = (context.size!, ratio);
    if (now == _taken) return;
    _taken = now;
    if (_picture != null) {
      setState(() {
        _picture = null;
        _isReady = false;
      });
    }
    _timer?.cancel();
    _timer = Timer(_settle, () => _take(now));
  }

  Future<void> _take((Size, double) wanted) async {
    final boundary =
        _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await boundary.toImage(pixelRatio: wanted.$2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    image.dispose();
    if (!mounted || wanted != _taken || bytes == null) return;
    final data = base64Encode(Uint8List.sublistView(bytes));
    setState(() => _picture = 'data:image/png;base64,$data');
  }

  void _update() {
    final drop = widget.isVisible
        ? 0
        : widget.hiddenDrop * (_taken?.$1.height ?? 0);
    _image?.setAttribute(
      'style',
      '$_fill;transition:opacity .4s,translate .4s;'
          'opacity:${widget.isVisible ? 1 : 0};translate:0 ${drop}px',
    );
    widget.isRunning && _isReady ? _motion?.play() : _motion?.pause();
  }

  _Element _float(_Element image) {
    _image = image;
    _motion = image.animate(
      [
        {'transform': 'translateY(0)', 'easing': 'ease-in-out'},
        {
          'transform': 'translateY(${-widget.height}px)',
          'easing': 'ease-in-out',
        },
        {'transform': 'translateY(0)'},
      ].jsify()!,
      {
        'duration': 6000,
        'delay': widget.delay * 1000,
        'iterations': double.infinity,
      }.jsify()!,
    );
    _update();
    return image;
  }

  @override
  Widget build(BuildContext context) {
    final ratio = MediaQuery.devicePixelRatioOf(context);
    WidgetsBinding.instance.addPostFrameCallback((_) => _check(ratio));
    return Stack(
      clipBehavior: Clip.none,
      children: [
        // 자리를 잡고 화면 읽기에 글을 알려 주는 일만 한다.
        ExcludeSemantics(
          excluding: !widget.isVisible,
          child: Visibility.maintain(visible: false, child: widget.child),
        ),
        Positioned.fill(
          left: -_margin,
          top: -_margin,
          right: -_margin,
          bottom: -_margin,
          child: ExcludeSemantics(
            child: Stack(
              fit: StackFit.expand,
              children: [
                if (!_isReady)
                  Transform.translate(
                    // 그리지 않은 것은 찍을 수 없어서, 감출 때도 화면 밖에 그린다.
                    offset: Offset(widget.isVisible ? 0 : -_outside, 0),
                    child: RepaintBoundary(
                      key: _boundary,
                      child: Padding(
                        padding: const EdgeInsets.all(_margin),
                        child: widget.child,
                      ),
                    ),
                  ),
                if (_picture case final picture?)
                  _BrowserView(
                    key: ValueKey(picture),
                    tagName: 'img',
                    onCreated: (element) {
                      _float(element)
                        ..setAttribute('alt', '')
                        ..addEventListener(
                          'load',
                          (JSAny _) {
                            if (!mounted || picture != _picture) return;
                            setState(() => _isReady = true);
                            _update();
                          }.toJS,
                        )
                        ..setAttribute('src', picture);
                    },
                  ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}

/// 브라우저가 직접 그리는 자리. 누르는 것은 뒤로 넘긴다.
class _BrowserView extends StatelessWidget {
  const _BrowserView({
    super.key,
    required this.tagName,
    required this.onCreated,
  });

  final String tagName;
  final void Function(_Element element) onCreated;

  @override
  Widget build(BuildContext context) => IgnorePointer(
    child: ExcludeSemantics(
      child: HtmlElementView.fromTagName(
        tagName: tagName,
        hitTestBehavior: PlatformViewHitTestBehavior.transparent,
        onElementCreated: (element) =>
            onCreated((element as _Element)..setAttribute('style', _fill)),
      ),
    ),
  );
}

const _fill = 'display:block;width:100%;height:100%;pointer-events:none';

@JS('requestAnimationFrame')
external int _requestAnimationFrame(JSFunction onFrame);

@JS('cancelAnimationFrame')
external void _cancelAnimationFrame(int frame);

extension type _Element(JSObject _) implements JSObject {
  external void setAttribute(String name, String value);
  external void addEventListener(String type, JSFunction listener);
  external _Animation animate(JSAny keyframes, JSAny options);
}

extension type _Animation(JSObject _) implements JSObject {
  external void play();
  external void pause();
}

extension type _Canvas(JSObject _) implements _Element {
  external int get width;
  external set width(int value);
  external int get height;
  external set height(int value);
  external _Brush getContext(String type);
}

extension type _Brush(JSObject _) implements JSObject {
  external set fillStyle(String value);
  external set strokeStyle(String value);
  external set lineWidth(double value);
  external set lineCap(String value);
  external void clearRect(num x, num y, num width, num height);
  external void beginPath();
  external void moveTo(num x, num y);
  external void lineTo(num x, num y);
  external void arc(num x, num y, num radius, num from, num to);
  external void fill();
  external void stroke();
  external void save();
  external void restore();
  external void translate(num x, num y);
  external void rotate(num angle);
}
