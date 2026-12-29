import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/finance.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../ui_041_chat/past_conditions.dart';
import 'analysis_target.dart';
import 'report_dialog.dart';

/// 추천받은 동네를 같은 눈금으로 나란히 보여 준다.
class CompareSection extends StatelessWidget {
  const CompareSection({super.key, required this.target});
  final AnalysisTarget target;

  @override
  Widget build(BuildContext context) {
    final rows = compareRows(target);
    final expenses = target.answers.finance[FinanceKey.expenses];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        CardLabel(target.countText),
        const SizedBox(height: 4),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 14,
          runSpacing: 10,
          children: [
            const PageTitle('종합 분석 보고서'),
            FilledButton(
              onPressed: () => showReport(context, target),
              child: const Text('보고서 보기 · 저장'),
            ),
          ],
        ),
        const SizedBox(height: 6),
        KoText(
          target.regions.length > 1
              ? '추천받은 동네를 같은 눈금으로 나란히 놓았어요. 순서는 추천 순위 그대로예요.'
              : '추천받은 동네의 점수와 비용을 모았어요.',
          style: smallMuted,
        ),
        if (target.reportNotice case final notice?) ...[
          const SizedBox(height: 6),
          KoText(notice, style: smallMuted),
        ],
        const Divider(height: 28),
        LayoutBuilder(
          builder: (context, box) {
            final columns = box.maxWidth >= 720 ? 2 : 1;
            final width = (box.maxWidth - 32 * (columns - 1)) / columns;
            return Wrap(
              spacing: 32,
              children: [
                for (final row in rows)
                  SizedBox(
                    width: width,
                    child: _CompareItem(row: row, regions: target.regions),
                  ),
              ],
            );
          },
        ),
        KoText(
          [
            target.regions.sourceNote,
            if (target.isExample)
              '가상 인물의 예시라 생활비와 이사비는 넣지 않았어요.'
            else if (expenses == null)
              '추천 챗봇의 ‘내 독립 예산’에 생활비를 적으면 한 달에 드는 돈에 더해요.',
          ].join(' '),
          style: smallMuted,
        ),
        if (!target.isExample) ...[
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerRight,
            child: OutlinedButton(
              onPressed: () => reusePastConditions(
                context,
                AppScope.of(context).recommendChat,
                target.item,
              ),
              child: const Text('이 조건 고쳐서 다시 추천받기'),
            ),
          ),
        ],
      ],
    );
  }
}

/// 큰 화면 제목.
class PageTitle extends StatelessWidget {
  const PageTitle(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) => Semantics(
    header: true,
    child: KoText(
      text,
      style: const TextStyle(
        fontSize: 28,
        height: 1.3,
        fontWeight: FontWeight.w800,
        color: AppColors.ink,
      ),
    ),
  );
}

/// 비교 한 줄. 값이 없는 동네는 null이고 0과 다르다.
class CompareRow {
  const CompareRow({
    required this.title,
    required this.basis,
    required this.values,
    required this.format,
    required this.best,
    this.lowIsBetter = false,
    this.full,
  });

  final String title;
  final String basis;
  final List<num?> values;
  final String Function(num value) format;

  /// 가장 좋은 곳에 붙이는 말.
  final String best;
  final bool lowIsBetter;

  /// 막대가 가득 찼을 때의 값. 없으면 가장 큰 값에 맞춘다.
  final double? full;

  /// 가장 좋은 값인지. 보이는 글자가 모두 같으면 고르지 않는다.
  bool isBest(num? value) {
    final known = values.nonNulls.toList();
    if (value == null || known.map(format).toSet().length < 2) return false;
    final top = known.reduce(lowIsBetter ? math.min : math.max);
    return format(value) == format(top);
  }

  double ratio(num? value) {
    if (value == null) return 0;
    final top = full ?? values.nonNulls.reduce(math.max).toDouble();
    return top == 0 ? 0 : value / top;
  }
}

/// 처음 필요한 돈 = 보증금 + 이사 등 초기 비용. 비용을 모르면 보증금만이다.
int? startCost(RecommendedRegion region, AnalysisTarget target) =>
    switch (region.detail?.depositWon) {
      null => null,
      final deposit => deposit + (_extra(target) ?? 0),
    };

/// 한 달에 드는 돈 = 월세 + 생활비. 생활비를 모르면 월세만이다.
int? monthlyCost(RecommendedRegion region, AnalysisTarget target) =>
    switch (region.detail?.rentWon) {
      null => null,
      final rent => rent + (target.answers.finance[FinanceKey.expenses] ?? 0),
    };

int? _extra(AnalysisTarget target) =>
    target.isExample ? null : target.answers.finance[FinanceKey.initialExtra];

List<CompareRow> compareRows(AnalysisTarget target) {
  final extra = _extra(target) ?? 0;
  final expenses = target.answers.finance[FinanceKey.expenses] ?? 0;
  List<num?> each(num? Function(RecommendedRegion region) pick) => [
    for (final region in target.regions) pick(region),
  ];
  String points(num value) => '${value.round()}점';
  String money(num value) => formatManwon(value.toInt());
  return [
    CompareRow(
      title: '종합 점수',
      basis: '100점 기준',
      values: each((region) => region.totalScore),
      format: points,
      best: '가장 높아요',
      full: 100,
    ),
    CompareRow(
      title: '평균 통근시간',
      basis: '희망 ${target.limit}분',
      values: each((region) => region.detail?.commute.averageMinutes),
      format: (value) => '${value.round()}분',
      best: '가장 짧아요',
      lowIsBetter: true,
    ),
    CompareRow(
      title: '처음 필요한 돈',
      basis: extra > 0 ? '보증금 + 이사 등 ${formatManwon(extra)}' : '보증금만 · 이사비 제외',
      values: each((region) => startCost(region, target)),
      format: money,
      best: '가장 적어요',
      lowIsBetter: true,
    ),
    CompareRow(
      title: '한 달에 드는 돈',
      basis: expenses > 0
          ? '월세 + 생활비 ${formatManwon(expenses)}'
          : '월세만 · 생활비 제외',
      values: each((region) => monthlyCost(region, target)),
      format: money,
      best: '가장 적어요',
      lowIsBetter: true,
    ),
    CompareRow(
      title: '1년 동안 드는 돈',
      basis: '한 달에 드는 돈 × 12 · 보증금 제외',
      values: each(
        (region) => switch (monthlyCost(region, target)) {
          null => null,
          final month => month * 12,
        },
      ),
      format: money,
      best: '가장 적어요',
      lowIsBetter: true,
    ),
    CompareRow(
      title: '생활 점수',
      basis: '100점 기준',
      values: each((region) => region.detail?.scores[ScoreKind.infrastructure]),
      format: points,
      best: '가장 높아요',
      full: 100,
    ),
  ];
}

class _CompareItem extends StatelessWidget {
  const _CompareItem({required this.row, required this.regions});
  final CompareRow row;
  final List<RecommendedRegion> regions;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 14),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          spacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Semantics(
              header: true,
              child: KoText(
                row.title,
                style: const TextStyle(
                  fontSize: 16.5,
                  fontWeight: FontWeight.w800,
                  color: AppColors.ink,
                ),
              ),
            ),
            KoText(row.basis, style: smallMuted),
          ],
        ),
        const SizedBox(height: 6),
        for (final (index, region) in regions.indexed)
          _bar(region.name, row.values[index]),
        const SizedBox(height: 12),
        const Divider(color: AppColors.line),
      ],
    ),
  );

  Widget _bar(String name, num? value) {
    final isBest = row.isBest(value);
    return MergeSemantics(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 5),
        child: Row(
          children: [
            SizedBox(width: 74, child: KoText(name, style: _barText)),
            Expanded(
              child: ExcludeSemantics(
                child: LinearProgressIndicator(
                  value: row.ratio(value),
                  minHeight: 10,
                  borderRadius: BorderRadius.circular(6),
                  backgroundColor: AppColors.track,
                  color: isBest ? AppColors.green : AppColors.softBar,
                ),
              ),
            ),
            SizedBox(
              width: 78,
              child: KoText(
                value == null ? '확인 어려움' : row.format(value),
                textAlign: TextAlign.end,
                style: _barText.copyWith(fontWeight: FontWeight.w700),
              ),
            ),
            SizedBox(
              width: 66,
              child: KoText(
                isBest ? row.best : '',
                textAlign: TextAlign.end,
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: AppColors.green,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

const _barText = TextStyle(fontSize: 13.5, height: 1.35, color: AppColors.text);
