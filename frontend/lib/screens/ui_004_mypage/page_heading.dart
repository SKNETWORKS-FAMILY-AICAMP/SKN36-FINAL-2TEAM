import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';

/// 마이페이지 안 화면의 제목 줄.
class PageHeading extends StatelessWidget {
  const PageHeading({
    super.key,
    required this.title,
    required this.note,
    this.action,
  });
  final String title;
  final String note;
  final Widget? action;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 10, bottom: 18),
    child: Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.end,
      spacing: 16,
      runSpacing: 10,
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const CardLabel('마이페이지'),
            Semantics(
              header: true,
              child: KoText(
                title,
                style: const TextStyle(
                  fontSize: 28,
                  height: 1.4,
                  fontWeight: FontWeight.w800,
                  color: AppColors.ink,
                ),
              ),
            ),
            KoText(note, style: const TextStyle(fontSize: 15)),
          ],
        ),
        ?action,
      ],
    ),
  );
}
