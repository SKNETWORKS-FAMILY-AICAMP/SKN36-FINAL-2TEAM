import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/a4_page.dart';
import '../../widgets/brand.dart';
import '../../widgets/ko_text.dart';
import '../ui_041_chat/past_conditions.dart';
import '../ui_041_chat/region_card.dart';
import 'analysis_target.dart';
import 'report.dart';

Future<void> showReport(BuildContext context, AnalysisTarget target) {
  final report = Report(target);
  final chat = AppScope.of(context).recommendChat;
  return showA4Dialog(
    context,
    title: '종합 분석 보고서',
    page: _ReportPage(report),
    html: () => report.html,
    notice: target.reportNotice,
    actions: (dialog) => [
      if (!target.isExample)
        OutlinedButton(
          onPressed: () {
            Navigator.pop(dialog);
            reusePastConditions(context, chat, target.item);
          },
          child: const KoText('이 조건 고쳐서 다시 추천받기'),
        ),
    ],
  );
}

/// 화면에 보이는 종이 한 장. 인쇄 문서는 [Report.html]이 만든다.
class _ReportPage extends StatelessWidget {
  const _ReportPage(this.report);
  final Report report;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Row(
        children: [
          const BrandLogo(compact: true),
          const Spacer(),
          Text(report.madeAt, style: _small),
        ],
      ),
      const Divider(color: AppColors.green, height: 22, thickness: 2),
      const Text(
        '종합 분석 보고서',
        style: TextStyle(
          fontSize: 27,
          fontWeight: FontWeight.w800,
          color: AppColors.ink,
        ),
      ),
      KoText(report.lead, style: const TextStyle(fontSize: 13)),
      const _Heading('내 조건'),
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: AppColors.selectedCard,
          borderRadius: BorderRadius.circular(8),
        ),
        child: _Grid(report.conditions),
      ),
      if (report.highlights.isNotEmpty) ...[
        const _Heading('한눈에 보기'),
        _Grid(report.highlights),
      ],
      _Heading(report.regions.length > 1 ? '동네 비교' : '추천 동네'),
      Table(
        columnWidths: const {0: FixedColumnWidth(104)},
        border: const TableBorder(
          horizontalInside: BorderSide(color: AppColors.line),
          bottom: BorderSide(color: AppColors.line),
        ),
        children: [
          _row('', [
            for (final (index, region) in report.regions.indexed)
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text('${index + 1}위 · 서울 ${region.district}', style: _small),
                  Text(
                    region.name,
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w800,
                      color: AppColors.ink,
                    ),
                  ),
                ],
              ),
          ]),
          _row('종합 점수', [
            for (final region in report.regions)
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    '${region.totalScore?.round() ?? '–'}점',
                    style: const TextStyle(
                      fontSize: 25,
                      height: 1.2,
                      fontWeight: FontWeight.w800,
                      color: AppColors.green,
                    ),
                  ),
                  ScoreBars(
                    scores:
                        region.detail?.scores ?? const <ScoreKind, double>{},
                  ),
                ],
              ),
          ]),
          for (final (name, values) in report.rows)
            _row(name, [
              for (final (strong, small) in values)
                Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (strong != null) KoText(strong, style: _strong),
                    for (final line in small) KoText(line, style: _small),
                  ],
                ),
            ]),
        ],
      ),
      const SizedBox(height: 16),
      for (final note in report.notes)
        KoText(note, style: _small.copyWith(fontSize: 10.5)),
    ],
  );

  TableRow _row(String name, List<Widget> cells) => TableRow(
    children: [
      Padding(
        padding: const EdgeInsets.symmetric(vertical: 7),
        child: KoText(
          name,
          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
        ),
      ),
      for (final cell in cells)
        Padding(padding: const EdgeInsets.fromLTRB(0, 7, 16, 7), child: cell),
    ],
  );
}

const _small = TextStyle(fontSize: 11, height: 1.5, color: AppColors.muted);
const _strong = TextStyle(
  fontSize: 13.5,
  height: 1.4,
  fontWeight: FontWeight.w700,
  color: AppColors.ink,
);

class _Heading extends StatelessWidget {
  const _Heading(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 14, bottom: 6),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 14.5,
        fontWeight: FontWeight.w800,
        color: AppColors.deepGreen,
      ),
    ),
  );
}

/// 네 칸씩 놓는 이름과 값.
class _Grid extends StatelessWidget {
  const _Grid(this.items);
  final List<(String, String)> items;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) => Wrap(
      spacing: 16,
      runSpacing: 8,
      children: [
        for (final (name, value) in items)
          SizedBox(
            width: (box.maxWidth - 48) / 4,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                KoText(name, style: _small),
                KoText(value, style: _strong),
              ],
            ),
          ),
      ],
    ),
  );
}
