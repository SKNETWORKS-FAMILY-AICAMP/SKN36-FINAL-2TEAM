import 'package:flutter/widgets.dart';

import '../app/theme.dart';

/// 붓글씨 로고(12-25 확정). 작은 자리에는 사람 그림을 뺀 것을 쓴다.
class BrandLogo extends StatelessWidget {
  const BrandLogo({super.key, this.compact = false});
  final bool compact;

  @override
  Widget build(BuildContext context) => Image.asset(
    compact ? 'assets/images/logo_small.webp' : 'assets/images/logo.webp',
    height: compact ? 40 : 56,
    excludeFromSemantics: true,
  );
}

/// 왼쪽 안내 칸 제목("추천 챗봇", "도우미 챗봇")과 왼쪽 위의 노란 장식선 세 개.
class RailTitleWithRays extends StatelessWidget {
  const RailTitleWithRays(this.title, {super.key});
  final String title;

  @override
  Widget build(BuildContext context) => Stack(
    clipBehavior: Clip.none,
    children: [
      const Positioned(
        left: -12,
        top: -12,
        child: ExcludeSemantics(
          child: CustomPaint(size: Size(24, 20), painter: _WarmRaysPainter()),
        ),
      ),
      Semantics(
        header: true,
        child: Text(
          title,
          style: const TextStyle(
            fontSize: 34,
            height: 1.22,
            letterSpacing: -1.3,
            fontWeight: FontWeight.w800,
            color: AppColors.ink,
          ),
        ),
      ),
    ],
  );
}

class _WarmRaysPainter extends CustomPainter {
  const _WarmRaysPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = AppColors.warmRay
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.6
      ..strokeCap = StrokeCap.round;
    canvas.drawLine(const Offset(3, 15), const Offset(0, 7), paint);
    canvas.drawLine(const Offset(9, 11), const Offset(8, 2), paint);
    canvas.drawLine(const Offset(14, 14), const Offset(19, 8), paint);
  }

  @override
  bool shouldRepaint(covariant _WarmRaysPainter oldDelegate) => false;
}
