import 'package:material_ui/material_ui.dart';

import '../../app/landing_look.dart';
import '../../app/theme.dart';

/// 그림 위에서도 읽히는 테두리 버튼.
ButtonStyle landingOutlined(LandingLook look) => OutlinedButton.styleFrom(
  backgroundColor: look.button,
  foregroundColor: look.buttonText,
  side: BorderSide(color: look.buttonLine, width: 1.5),
);

/// 제목 위 작은 글. ‘첫 독립’에 손으로 그은 듯한 밑줄을 넣는다.
class LandingEyebrow extends StatelessWidget {
  const LandingEyebrow({super.key, required this.look, required this.size});
  final LandingLook look;
  final double size;

  @override
  Widget build(BuildContext context) {
    final style = TextStyle(
      fontSize: size,
      height: 1.4,
      fontWeight: FontWeight.w800,
      color: look.kicker,
    );
    return Semantics(
      label: '서울에서 시작하는 첫 독립',
      excludeSemantics: true,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Text('서울에서 시작하는 ', style: style),
          CustomPaint(
            foregroundPainter: _Underline(look.stroke),
            child: Text('첫 독립', style: style),
          ),
        ],
      ),
    );
  }
}

class _Underline extends CustomPainter {
  const _Underline(this.color);
  final Color color;

  @override
  void paint(Canvas canvas, Size size) => canvas.drawPath(
    Path()
      ..moveTo(0, size.height + 5)
      ..quadraticBezierTo(
        size.width * 0.45,
        size.height - 1,
        size.width,
        size.height + 3,
      ),
    Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 3.4
      ..strokeCap = StrokeCap.round,
  );

  @override
  bool shouldRepaint(_Underline old) => old.color != color;
}

/// 집 둘레에 떠 있는 말풍선. 누르는 것이 아니라 무엇을 하는지 알려 주는 글이다.
class SpeechBubble extends StatelessWidget {
  const SpeechBubble({
    super.key,
    required this.icon,
    required this.text,
    required this.size,
    this.tailOnRight = false,
  });

  final IconData icon;
  final String text;
  final double size;
  final bool tailOnRight;

  @override
  Widget build(BuildContext context) => CustomPaint(
    painter: _BubblePainter(tailOnRight: tailOnRight),
    child: Padding(
      padding: EdgeInsets.symmetric(
        horizontal: size * 1.05,
        vertical: size * 0.72,
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: size * 1.35, color: AppColors.green),
          SizedBox(width: size * 0.4),
          Text(
            text,
            style: TextStyle(
              fontSize: size,
              height: 1.2,
              fontWeight: FontWeight.w700,
              color: AppColors.ink,
            ),
          ),
        ],
      ),
    ),
  );
}

class _BubblePainter extends CustomPainter {
  const _BubblePainter({required this.tailOnRight});
  final bool tailOnRight;

  @override
  void paint(Canvas canvas, Size size) {
    final x = tailOnRight ? size.width * 0.76 : size.width * 0.24;
    final toward = tailOnRight ? 1 : -1;
    final reach = size.height * 0.34;
    final bubble = Path()
      ..addRRect(
        RRect.fromRectAndRadius(
          Offset.zero & size,
          Radius.circular(size.height / 2),
        ),
      );
    final tail = Path()
      ..moveTo(x - reach * 0.6, size.height - 2)
      ..quadraticBezierTo(
        x,
        size.height + reach * 0.5,
        x + reach * 0.9 * toward,
        size.height + reach,
      )
      ..quadraticBezierTo(
        x + reach * 0.7,
        size.height + reach * 0.3,
        x + reach * 0.6,
        size.height - 2,
      )
      ..close();
    final shape = Path.combine(PathOperation.union, bubble, tail);
    canvas
      ..drawShadow(shape, AppColors.calloutShadow, 5, true)
      ..drawPath(shape, Paint()..color = AppColors.paper);
  }

  @override
  bool shouldRepaint(_BubblePainter old) => old.tailOnRight != tailOnRight;
}

/// 두 캐릭터가 손을 흔들 때 나오는 새해 인사.
class GreetingBubble extends StatelessWidget {
  const GreetingBubble({super.key, required this.scale});
  final double scale;

  @override
  Widget build(BuildContext context) => CustomPaint(
    painter: _GreetingPainter(scale),
    child: SizedBox(
      height: 66 * scale,
      child: Padding(
        padding: EdgeInsets.symmetric(horizontal: 28 * scale),
        child: Center(
          widthFactor: 1,
          child: Text(
            '새해 복 많이 받으세요',
            maxLines: 1,
            softWrap: false,
            style: TextStyle(
              fontSize: 31 * scale,
              height: 1.1,
              fontWeight: FontWeight.w700,
              color: AppColors.ink,
            ),
          ),
        ),
      ),
    ),
  );
}

class _GreetingPainter extends CustomPainter {
  const _GreetingPainter(this.scale);
  final double scale;

  @override
  void paint(Canvas canvas, Size size) {
    final x = size.width / 2;
    final bottom = size.height;
    final shape = Path.combine(
      PathOperation.union,
      Path()..addRRect(
        RRect.fromRectAndRadius(
          Offset.zero & size,
          Radius.circular(size.height / 2),
        ),
      ),
      Path()
        ..moveTo(x - 18 * scale, bottom - 6 * scale)
        ..quadraticBezierTo(
          x - 10 * scale,
          bottom + 16 * scale,
          x - 26 * scale,
          bottom + 28 * scale,
        )
        ..quadraticBezierTo(
          x + 8 * scale,
          bottom + 22 * scale,
          x + 16 * scale,
          bottom - 6 * scale,
        )
        ..close(),
    );
    canvas
      ..drawShadow(shape, AppColors.calloutShadow, 5, true)
      ..drawPath(shape, Paint()..color = AppColors.paper);
  }

  @override
  bool shouldRepaint(_GreetingPainter old) => old.scale != scale;
}
