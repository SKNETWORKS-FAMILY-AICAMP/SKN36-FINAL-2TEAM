import 'dart:math';
import 'dart:ui';

/// 눈송이 하나. 자리와 속도는 화면 크기에 대한 비율이다.
class Flake {
  const Flake({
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

  /// 눈 결정 하나를 이루는 선들. 가운데가 (0, 0)이다.
  static final List<(Offset, Offset)> crystalLines = _makeCrystal();

  static List<(Offset, Offset)> _makeCrystal() {
    final lines = <(Offset, Offset)>[];
    for (var i = 0; i < 6; i++) {
      final turn = i * pi / 3;
      Offset spot(double x, double y) =>
          Offset(x * cos(turn) - y * sin(turn), x * sin(turn) + y * cos(turn));
      lines
        ..add((Offset.zero, spot(7, 0)))
        ..add((spot(4, 0), spot(6.4, 2.6)))
        ..add((spot(4, 0), spot(6.4, -2.6)));
    }
    return lines;
  }

  static List<Flake> make(int count) {
    // 화면을 다시 그려도 눈송이가 튀지 않게 늘 같은 자리에서 시작한다.
    final random = Random(1);
    return [
      for (var i = 0; i < count; i++)
        Flake(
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
