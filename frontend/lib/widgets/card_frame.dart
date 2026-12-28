import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 대화 안에 놓는 카드의 공통 모양.
class CardFrame extends StatelessWidget {
  const CardFrame({
    super.key,
    required this.label,
    required this.title,
    required this.children,
  });

  final String label;
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.all(18),
    decoration: BoxDecoration(
      color: AppColors.card,
      border: Border.all(color: AppColors.rule),
      borderRadius: BorderRadius.circular(16),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        CardLabel(label),
        const SizedBox(height: 5),
        CardTitle(title),
        const SizedBox(height: 10),
        ...children,
      ],
    ),
  );
}

class CardLabel extends StatelessWidget {
  const CardLabel(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) => KoText(
    text,
    style: const TextStyle(
      fontSize: 12.5,
      fontWeight: FontWeight.w700,
      color: AppColors.green,
    ),
  );
}

class CardTitle extends StatelessWidget {
  const CardTitle(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) => Semantics(
    header: true,
    child: KoText(
      text,
      style: const TextStyle(
        fontSize: 20,
        height: 1.35,
        fontWeight: FontWeight.w800,
        color: AppColors.ink,
      ),
    ),
  );
}

/// 왼쪽 이름, 오른쪽 값.
class ValueRow extends StatelessWidget {
  const ValueRow(this.label, this.value, {super.key, this.color});
  final String label;
  final String value;
  final Color? color;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 6),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(
          flex: 5,
          child: KoText(
            label,
            style: const TextStyle(fontSize: 14, color: AppColors.muted),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          flex: 6,
          child: KoText(
            value,
            textAlign: TextAlign.end,
            style: TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              color: color ?? AppColors.ink,
            ),
          ),
        ),
      ],
    ),
  );
}

const smallMuted = TextStyle(
  fontSize: 13,
  height: 1.55,
  color: AppColors.muted,
);
const warningText = TextStyle(
  fontSize: 13.5,
  height: 1.5,
  fontWeight: FontWeight.w700,
  color: AppColors.warning,
);
