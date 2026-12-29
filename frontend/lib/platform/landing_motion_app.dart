import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

import 'snow_flake.dart';

/// [isRunning]인 동안만 흐르는 시간(초). 멈추면 그 자리에 선다.
abstract class _ClockState<T extends StatefulWidget> extends State<T>
    with SingleTickerProviderStateMixin {
  final clock = ValueNotifier<double>(0);
  late final Ticker _ticker;
  double _before = 0;

  bool get isRunning;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(
      (elapsed) => clock.value = _before + elapsed.inMicroseconds / 1e6,
    );
    if (isRunning) _ticker.start();
  }

  @override
  void didUpdateWidget(T oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (isRunning == _ticker.isActive) return;
    if (isRunning) {
      _before = clock.value;
      _ticker.start();
    } else {
      _ticker.stop();
    }
  }

  @override
  void dispose() {
    _ticker.dispose();
    clock.dispose();
    super.dispose();
  }
}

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

class _SnowfallState extends _ClockState<Snowfall> {
  late List<Flake> _flakes = Flake.make(widget.count);

  @override
  bool get isRunning => widget.isRunning;

  @override
  void didUpdateWidget(Snowfall oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.count != oldWidget.count) _flakes = Flake.make(widget.count);
  }

  @override
  Widget build(BuildContext context) => IgnorePointer(
    child: RepaintBoundary(
      child: CustomPaint(
        size: Size.infinite,
        painter: _SnowPainter(_flakes, clock, widget.color),
      ),
    ),
  );
}

class _SnowPainter extends CustomPainter {
  const _SnowPainter(this.flakes, this.clock, this.color)
    : super(repaint: clock);

  final List<Flake> flakes;
  final ValueNotifier<double> clock;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final fill = Paint()..color = color.withValues(alpha: 0.6);
    final line = Paint()
      ..color = color.withValues(alpha: 0.7)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.7
      ..strokeCap = StrokeCap.round;
    for (final flake in flakes) {
      final at = flake.at(clock.value, size);
      if (!flake.isCrystal) {
        canvas.drawCircle(at, flake.radius, fill);
        continue;
      }
      canvas
        ..save()
        ..translate(at.dx, at.dy)
        ..rotate(clock.value * 0.5 + flake.phase)
        ..drawPath(_crystal, line)
        ..restore();
    }
  }

  static final _crystal = _makeCrystal();

  static Path _makeCrystal() {
    final path = Path();
    for (final (from, to) in Flake.crystalLines) {
      path
        ..moveTo(from.dx, from.dy)
        ..lineTo(to.dx, to.dy);
    }
    return path;
  }

  @override
  bool shouldRepaint(_SnowPainter old) =>
      old.flakes != flakes || old.color != color;
}

/// 자식을 아주 조금 위로 띄웠다 내린다.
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

class _FloatingState extends _ClockState<Floating> {
  static const _seconds = 6;
  static const _fade = Duration(milliseconds: 400);

  @override
  bool get isRunning => widget.isRunning;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder(
    valueListenable: clock,
    builder: (context, time, child) {
      final turn = (time + widget.delay) / _seconds % 1;
      final up = Curves.easeInOut.transform(1 - (turn * 2 - 1).abs());
      return Transform.translate(
        offset: Offset(0, -widget.height * up),
        child: child,
      );
    },
    child: AnimatedSlide(
      offset: Offset(0, widget.isVisible ? 0 : widget.hiddenDrop),
      duration: _fade,
      child: AnimatedOpacity(
        opacity: widget.isVisible ? 1 : 0,
        duration: _fade,
        child: widget.child,
      ),
    ),
  );
}
