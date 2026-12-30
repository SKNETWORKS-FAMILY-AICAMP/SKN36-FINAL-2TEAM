import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 목업 v8.40의 붓터치 X 닫기 단추(누르는 영역 44 × 44).
class DialogCloseButton extends StatelessWidget {
  const DialogCloseButton({super.key, this.onPressed});
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) => IconButton(
    onPressed: onPressed ?? () => Navigator.pop(context),
    tooltip: '창 닫기',
    constraints: const BoxConstraints.tightFor(width: 44, height: 44),
    padding: const EdgeInsets.all(12),
    icon: const CustomPaint(
      size: Size.square(20),
      painter: _BrushClosePainter(),
    ),
  );
}

class _BrushClosePainter extends CustomPainter {
  const _BrushClosePainter();

  static final Path _brushX = _buildPath();

  static Path _buildPath() {
    final first = Path()
      ..moveTo(3.2, 4.6)
      ..cubicTo(4.0, 3.2, 5.6, 3.3, 6.7, 4.5)
      ..relativeCubicTo(4.0, 4.4, 8.3, 9.0, 14.0, 14.7)
      ..relativeCubicTo(0.5, 0.5, 0.3, 1.2, -0.4, 1.1)
      ..cubicTo(15.6, 17.0, 8.5, 11.3, 3.5, 6.3)
      ..cubicTo(3.0, 5.8, 2.9, 5.2, 3.2, 4.6)
      ..close();
    final second = Path()
      ..moveTo(20.3, 3.3)
      ..relativeCubicTo(0.7, -0.3, 1.2, 0.3, 0.8, 1.0)
      ..cubicTo(17.3, 9.7, 11.5, 15.8, 6.4, 20.2)
      ..relativeCubicTo(-1.2, 1.0, -2.7, 1.0, -3.2, -0.1)
      ..relativeCubicTo(-0.3, -0.7, 0.0, -1.3, 0.6, -1.9)
      ..cubicTo(9.0, 13.6, 15.0, 8.0, 20.3, 3.3)
      ..close();
    return Path()
      ..addPath(first, Offset.zero)
      ..addPath(second, Offset.zero);
  }

  @override
  void paint(Canvas canvas, Size size) {
    canvas
      ..save()
      ..scale(size.width / 24, size.height / 24)
      ..drawPath(_brushX, Paint()..color = AppColors.closeInk)
      ..restore();
  }

  @override
  bool shouldRepaint(covariant _BrushClosePainter oldDelegate) => false;
}

/// 앱의 모든 창. 제목 줄의 붓터치 닫기 단추와 바깥 누르기, Esc로 닫을 수 있다.
Future<T?> showAppDialog<T>(
  BuildContext context, {
  required String title,
  required List<Widget> children,
  List<Widget> Function(BuildContext context)? actions,
  double maxWidth = 520,
  bool keepsHeight = false,
}) => showDialog<T>(
  context: context,
  barrierColor: AppColors.dialogBarrier,
  builder: (context) => Dialog(
    insetPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 24),
    child: ConstrainedBox(
      constraints: BoxConstraints(
        maxWidth: maxWidth,
        minHeight: keepsHeight ? double.infinity : 0,
      ),
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(22, 14, 22, 22),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Semantics(
                    header: true,
                    child: KoText(
                      title,
                      style: const TextStyle(
                        fontSize: 20,
                        height: 1.35,
                        fontWeight: FontWeight.w800,
                        color: AppColors.ink,
                      ),
                    ),
                  ),
                ),
                const DialogCloseButton(),
              ],
            ),
            const SizedBox(height: 8),
            ...children,
            if (actions != null) ...[
              const SizedBox(height: 20),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 8,
                children: actions(context),
              ),
            ],
          ],
        ),
      ),
    ),
  ),
);

/// 읽고 닫기만 하는 안내 창.
Future<void> showInfoDialog(
  BuildContext context, {
  required String title,
  required String message,
}) => showAppDialog<void>(
  context,
  title: title,
  children: [KoText(message, style: dialogText)],
  actions: (context) => [
    FilledButton(
      onPressed: () => Navigator.pop(context),
      child: const Text('확인했어요'),
    ),
  ],
);

/// 할지 말지 묻는 창. 창을 그냥 닫으면 false다.
Future<bool> confirmDialog(
  BuildContext context, {
  required String title,
  required String message,
  required String confirm,
  String cancel = '취소',
}) async =>
    await showAppDialog<bool>(
      context,
      title: title,
      children: [KoText(message, style: dialogText)],
      actions: (context) => [
        OutlinedButton(
          onPressed: () => Navigator.pop(context, false),
          child: Text(cancel),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, true),
          child: Text(confirm),
        ),
      ],
    ) ??
    false;

const dialogText = TextStyle(fontSize: 15, height: 1.65);

/// 잠깐 나오는 알림. 대화 입력 칸과 보내기 단추를 가리지 않게 그 위에 띄운다.
void showNotice(BuildContext context, String message) {
  final width = MediaQuery.sizeOf(context).width;
  final side = width > 560 ? (width - 520) / 2 : 16.0;
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: KoText(message),
        margin: EdgeInsets.fromLTRB(side, 0, side, 124),
      ),
    );
}
