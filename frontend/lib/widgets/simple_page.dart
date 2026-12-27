import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 그림, 제목, 설명, 버튼만 있는 화면(준비 중, 없는 주소).
class SimplePage extends StatelessWidget {
  const SimplePage({
    super.key,
    required this.image,
    required this.title,
    required this.message,
    this.actions = const [],
  });

  final String image;
  final String title;
  final String message;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) => Center(
    child: SingleChildScrollView(
      padding: const EdgeInsets.all(28),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460),
        child: Column(
          children: [
            Image.asset(image, height: 190, excludeFromSemantics: true),
            const SizedBox(height: 22),
            Semantics(
              header: true,
              child: KoText(
                title,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 25,
                  height: 1.35,
                  fontWeight: FontWeight.w800,
                  color: AppColors.ink,
                ),
              ),
            ),
            const SizedBox(height: 12),
            KoText(
              message,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 16, height: 1.65),
            ),
            const SizedBox(height: 24),
            Wrap(
              spacing: 10,
              runSpacing: 10,
              alignment: WrapAlignment.center,
              children: actions,
            ),
          ],
        ),
      ),
    ),
  );
}
