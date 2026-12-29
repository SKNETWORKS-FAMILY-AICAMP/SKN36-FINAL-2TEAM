import 'dart:async';
import 'dart:js_interop';

import 'package:material_ui/material_ui.dart';

// 웹의 Flutter는 스크롤하는 동안 화면 전체를 매번 다시 그린다. 4K 화면에서는 한 번에
// 0.08초쯤 걸려 끊기므로, 한 화면을 넘길 때는 Flutter가 도착한 모습만 한 번 그리고
// 넘어가는 움직임은 브라우저의 화면 전환(View Transition)에 맡긴다.

/// [jump]로 화면을 한 번에 옮기고, 그 사이를 [distance]만큼 미끄러지듯 잇는다.
/// 아래로 가면 [distance]가 양수다. 맨 위 [headerHeight]만큼은 제자리에 둔다.
/// 브라우저가 할 수 없으면 아무것도 옮기지 않고 false를 준다.
Future<bool> slideScreen({
  required double distance,
  required double headerHeight,
  required Duration duration,
  required Cubic curve,
  required VoidCallback jump,
}) async {
  if (_document.startViewTransition == null) return false;
  final header = _copyHeader(headerHeight);
  if (header == null) return false;
  final style = _document.createElement('style')
    ..textContent = _css(isDown: distance > 0);
  _document.head.append(style);
  _document.body.append(header);
  try {
    final transition = _document.beginViewTransition((() {}).toJS);
    try {
      await transition.ready.toDart;
    } catch (_) {
      // 창이 가려져 있거나 크기가 바뀌는 중이면 브라우저가 전환을 거절한다.
      return false;
    }
    // 멈춘 채로 걸어 두어야 도착한 모습을 그릴 때까지 전환이 끝나지 않는다.
    final motions = [
      _move('old', from: 0, to: -distance, duration, curve),
      _move('new', from: distance, to: 0, duration, curve),
    ];
    jump();
    await WidgetsBinding.instance.endOfFrame;
    // 그린 것이 화면에 올라올 때까지 두 번 기다린다.
    await _nextFrame();
    await _nextFrame();
    for (final motion in motions) {
      motion.play();
    }
    await transition.finished.toDart;
    return true;
  } finally {
    header.remove();
    style.remove();
  }
}

/// 위쪽 메뉴는 움직이지 않게 따로 떼어 그 자리에 둔다.
_Canvas? _copyHeader(double height) {
  final drawn = _document
      .querySelector('flt-glass-pane')
      ?.shadowRoot
      ?.querySelectorAll('flt-canvas-container canvas');
  if (drawn == null || drawn.length == 0) return null;
  final width = drawn.item(0).width;
  final ratio = width / _innerWidth;
  final header = _document.createElement('canvas') as _Canvas
    ..width = width
    ..height = (height * ratio).ceil()
    ..setAttribute(
      'style',
      'position:fixed;left:0;top:0;width:100%;height:${height}px;'
          'pointer-events:none;view-transition-name:$_headerName',
    );
  final brush = header.getContext('2d');
  for (var i = 0; i < drawn.length; i++) {
    brush.drawImage(drawn.item(i), 0, 0);
  }
  return header;
}

const _headerName = 'landing-header';

/// 브라우저가 원래 하는 서서히 바뀌는 효과를 끈다. 두 화면에 함께 찍힌 메뉴가
/// 겹치는 곳에서는, 메뉴가 화면 밖으로 나가는 쪽을 위에 둔다.
String _css({required bool isDown}) =>
    '''
::view-transition-group(root), ::view-transition-group($_headerName),
::view-transition-image-pair(root), ::view-transition-image-pair($_headerName),
::view-transition-old(root), ::view-transition-new(root),
::view-transition-old($_headerName), ::view-transition-new($_headerName) {
  animation: none;
  mix-blend-mode: normal;
}
::view-transition-old($_headerName) { display: none; }
::view-transition-${isDown ? 'old' : 'new'}(root) { z-index: 1; }
''';

_Animation _move(
  String side,
  Duration duration,
  Cubic curve, {
  required double from,
  required double to,
}) => _document.documentElement.animate(
  [
    {'transform': 'translateY(${from}px)'},
    {'transform': 'translateY(${to}px)'},
  ].jsify()!,
  {
    'duration': duration.inMilliseconds,
    'easing': 'cubic-bezier(${curve.a},${curve.b},${curve.c},${curve.d})',
    'fill': 'both',
    'pseudoElement': '::view-transition-$side(root)',
  }.jsify()!,
)..pause();

Future<void> _nextFrame() {
  final done = Completer<void>();
  _requestAnimationFrame(((double _) => done.complete()).toJS);
  return done.future;
}

@JS('document')
external _Document get _document;

@JS('innerWidth')
external int get _innerWidth;

@JS('requestAnimationFrame')
external int _requestAnimationFrame(JSFunction onFrame);

extension type _Document(JSObject _) implements JSObject {
  external JSFunction? get startViewTransition;
  @JS('startViewTransition')
  external _Transition beginViewTransition(JSFunction update);
  external _Element get documentElement;
  external _Element get head;
  external _Element get body;
  external _Element? querySelector(String selector);
  external _Element createElement(String tagName);
}

extension type _Transition(JSObject _) implements JSObject {
  external JSPromise get ready;
  external JSPromise get finished;
}

extension type _Element(JSObject _) implements JSObject {
  external _ShadowRoot? get shadowRoot;
  external set textContent(String value);
  external void setAttribute(String name, String value);
  external void append(JSObject child);
  external void remove();
  external _Animation animate(JSAny keyframes, JSAny options);
}

extension type _ShadowRoot(JSObject _) implements JSObject {
  external _Canvases querySelectorAll(String selector);
}

extension type _Canvases(JSObject _) implements JSObject {
  external int get length;
  external _Canvas item(int index);
}

extension type _Canvas(JSObject _) implements _Element {
  external int get width;
  external set width(int value);
  external set height(int value);
  external _Brush getContext(String type);
}

extension type _Brush(JSObject _) implements JSObject {
  external void drawImage(JSObject image, num x, num y);
}

extension type _Animation(JSObject _) implements JSObject {
  external void play();
  external void pause();
}
