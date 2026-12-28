import 'dart:math';

import 'package:flutter/scheduler.dart';
import 'package:material_ui/material_ui.dart';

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
  late List<_Flake> _flakes = _Flake.make(widget.count);

  @override
  bool get isRunning => widget.isRunning;

  @override
  void didUpdateWidget(Snowfall oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.count != oldWidget.count) _flakes = _Flake.make(widget.count);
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

/// 눈송이 하나. 자리와 속도는 화면 크기에 대한 비율이다.
class _Flake {
  const _Flake({
    required this.x,
    required this.y,
    required this.radius,
    required this.speed,
    required this.phase,
    required this.isCrystal,
  });

  final double x;
  final double y;
  final double radius;
  final double speed;
  final double phase;
  final bool isCrystal;

  static List<_Flake> make(int count) {
    // 화면을 다시 그려도 눈송이가 튀지 않게 늘 같은 자리에서 시작한다.
    final random = Random(1);
    return [
      for (var i = 0; i < count; i++)
        _Flake(
          x: random.nextDouble(),
          y: random.nextDouble(),
          radius: i % 9 == 0
              ? 4.6 + random.nextDouble() * 2.4
              : 1.3 + random.nextDouble() * 2.6,
          speed: 0.045 + random.nextDouble() * 0.06,
          phase: random.nextDouble() * 7,
          isCrystal: i % 18 == 0,
        ),
    ];
  }

  Offset at(double time, Size size) {
    const span = 1.05;
    final fallen = y + speed * time;
    // 바닥에 닿으면 다른 자리의 하늘에서 다시 내린다.
    final sway = sin(time * 0.7 + phase) * 0.009;
    return Offset(
      ((x + (fallen ~/ span) * 0.37) % 1 + sway) * size.width,
      (fallen % span - 0.03) * size.height,
    );
  }
}

class _SnowPainter extends CustomPainter {
  const _SnowPainter(this.flakes, this.clock, this.color)
    : super(repaint: clock);

  final List<_Flake> flakes;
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
    for (var i = 0; i < 6; i++) {
      final turn = i * pi / 3;
      Offset spot(double x, double y) =>
          Offset(x * cos(turn) - y * sin(turn), x * sin(turn) + y * cos(turn));
      final branch = spot(4, 0);
      for (final end in [spot(6.4, 2.6), spot(6.4, -2.6)]) {
        path
          ..moveTo(branch.dx, branch.dy)
          ..lineTo(end.dx, end.dy);
      }
      final tip = spot(7, 0);
      path
        ..moveTo(0, 0)
        ..lineTo(tip.dx, tip.dy);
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
    required this.delay,
    required this.child,
  });

  final bool isRunning;

  /// 여러 개가 한꺼번에 움직이지 않게 어긋나는 시간(초).
  final double delay;
  final Widget child;

  @override
  State<Floating> createState() => _FloatingState();
}

class _FloatingState extends _ClockState<Floating> {
  static const _seconds = 6;
  static const _height = 7.0;

  @override
  bool get isRunning => widget.isRunning;

  @override
  Widget build(BuildContext context) => ValueListenableBuilder(
    valueListenable: clock,
    builder: (context, time, child) {
      final turn = (time + widget.delay) / _seconds % 1;
      final up = Curves.easeInOut.transform(1 - (turn * 2 - 1).abs());
      return Transform.translate(
        offset: Offset(0, -_height * up),
        child: child,
      );
    },
    child: widget.child,
  );
}
