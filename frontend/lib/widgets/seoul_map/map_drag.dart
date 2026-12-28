import 'package:flutter/gestures.dart';

/// 페이지 안에 놓인 지도를 손가락으로 끄는 동작을 가린다.
///
/// 옆으로 밀거나 두 손가락을 쓰면 지도를 움직이고, 위아래로 밀면 페이지에 넘긴다.
/// 넘기지 않으면 휴대폰에서 지도에 걸려 페이지가 내려가지 않는다.
class MapDragRecognizer extends OneSequenceGestureRecognizer {
  MapDragRecognizer()
    : super(supportedDevices: const {PointerDeviceKind.touch});

  /// 페이지 넘기기보다 먼저 정하도록 스크롤 기준(18)보다 짧게 둔다.
  static const _decideAfter = 8.0;

  void Function()? onHeld;
  void Function(int pointer)? onLost;
  final Map<int, Offset> _starts = {};
  bool _isDecided = false;

  @override
  void addAllowedPointer(PointerDownEvent event) {
    super.addAllowedPointer(event);
    _starts[event.pointer] = event.position;
    if (_starts.length > 1) _decide(GestureDisposition.accepted);
  }

  @override
  void handleEvent(PointerEvent event) {
    final start = _starts[event.pointer];
    if (event is PointerMoveEvent && !_isDecided && start != null) {
      final moved = event.position - start;
      if (moved.distance > _decideAfter) {
        _decide(
          moved.dx.abs() > moved.dy.abs()
              ? GestureDisposition.accepted
              : GestureDisposition.rejected,
        );
      }
    }
    if (event is PointerUpEvent || event is PointerCancelEvent) {
      _starts.remove(event.pointer);
      stopTrackingPointer(event.pointer);
    }
  }

  void _decide(GestureDisposition disposition) {
    _isDecided = true;
    resolve(disposition);
    if (disposition == GestureDisposition.accepted) onHeld?.call();
  }

  @override
  void rejectGesture(int pointer) {
    super.rejectGesture(pointer);
    _starts.remove(pointer);
    onLost?.call(pointer);
  }

  @override
  void didStopTrackingLastPointer(int pointer) {
    _starts.clear();
    _isDecided = false;
  }

  @override
  String get debugDescription => 'map drag';
}
