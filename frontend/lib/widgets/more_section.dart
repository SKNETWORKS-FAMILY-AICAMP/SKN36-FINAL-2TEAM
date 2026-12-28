import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 눌러서 펼치는 자세한 설명.
class MoreSection extends StatelessWidget {
  const MoreSection({super.key, required this.title, required this.children});
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => ExpansionTile(
    title: KoText(
      title,
      style: const TextStyle(
        fontSize: 14.5,
        fontWeight: FontWeight.w700,
        color: AppColors.deepGreen,
      ),
    ),
    controlAffinity: ListTileControlAffinity.leading,
    tilePadding: EdgeInsets.zero,
    childrenPadding: const EdgeInsets.only(bottom: 14),
    expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
    iconColor: AppColors.green,
    collapsedIconColor: AppColors.green,
    shape: const Border(),
    collapsedShape: const Border(),
    children: children,
  );
}

/// 줄과 칸이 있는 작은 표. 첫 칸은 이름, 나머지는 값이다.
class SmallTable extends StatelessWidget {
  const SmallTable({super.key, required this.head, required this.rows});
  final List<String> head;
  final List<List<String>> rows;

  @override
  Widget build(BuildContext context) => Table(
    border: const TableBorder(
      horizontalInside: BorderSide(color: AppColors.line),
      bottom: BorderSide(color: AppColors.line),
    ),
    defaultVerticalAlignment: TableCellVerticalAlignment.middle,
    children: [_row(head, isHead: true), for (final row in rows) _row(row)],
  );

  TableRow _row(List<String> cells, {bool isHead = false}) => TableRow(
    children: [
      for (final (index, cell) in cells.indexed)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
          child: KoText(
            cell,
            textAlign: index == 0 ? TextAlign.start : TextAlign.end,
            style: TextStyle(
              fontSize: 13.5,
              fontWeight: isHead || index == 0
                  ? FontWeight.w700
                  : FontWeight.w400,
              color: isHead ? AppColors.muted : AppColors.text,
            ),
          ),
        ),
    ],
  );
}
