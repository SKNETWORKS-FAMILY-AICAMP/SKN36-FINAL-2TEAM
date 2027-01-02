import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import 'recommend_chat_controller.dart';

/// 종합 점수의 차이를 항목별로 나눠, 가장 크게 밀린 항목과 앞선 항목을 고른다.
/// 앞선 항목이 여럿이면 통근을 먼저 말한다. 통근이 짧은데 왜 낮은지를 가장 궁금해한다.
({ScoreKind? worse, ScoreKind? better}) compareScores(
  RecommendedRegion region,
  RecommendedRegion base,
) {
  double gap(ScoreKind kind) =>
      (region.detail?.contributions[kind] ?? 0) -
      (base.detail?.contributions[kind] ?? 0);
  final byGap = [...ScoreKind.values]..sort((a, b) => gap(a).compareTo(gap(b)));
  final worse = byGap.first;
  final better = gap(ScoreKind.commute) > 0 ? ScoreKind.commute : byGap.last;
  return (
    worse: gap(worse) < 0 ? worse : null,
    better: gap(better) > 0 ? better : null,
  );
}

/// 서버에서 받은 항목별 기여점수만 비교한다. 거리나 월세를 임의로 추정하지 않는다.
String? commuteTradeoff(RecommendedRegion winner, RecommendedRegion other) {
  final a = winner.detail;
  final b = other.detail;
  if (a == null || b == null || !a.commute.verified || !b.commute.verified) {
    return null;
  }
  final longer = a.commute.averageMinutes;
  final shorter = b.commute.averageMinutes;
  final total = winner.totalScore;
  final base = other.totalScore;
  if (longer == null ||
      shorter == null ||
      total == null ||
      base == null ||
      ![longer, shorter, total, base].every((x) => x.isFinite) ||
      longer.round() <= shorter.round() ||
      total - base < 0.1) {
    return null;
  }
  final differences = <ScoreKind, double>{};
  for (final kind in ScoreKind.values) {
    final x = a.contributions[kind];
    final y = b.contributions[kind];
    if (x == null || y == null || !x.isFinite || !y.isFinite) return null;
    differences[kind] = x - y;
  }
  final gap = total - base;
  if ((differences.values.reduce((x, y) => x + y) - gap).abs() > 0.05 ||
      differences[ScoreKind.commute]! >= -0.05) {
    return null;
  }
  final parts = differences.entries
      .where((e) => e.value.abs() >= 0.05)
      .map(
        (e) =>
            '${e.key.label} ${e.value > 0 ? "+" : ""}${e.value.toStringAsFixed(1)}점',
      );
  return '${other.name}보다 평균 통근이 ${longer.round() - shorter.round()}분 더 걸려도 종합 점수는 ${gap.toStringAsFixed(1)}점 높아요.\n비중을 반영한 차이 · ${parts.join(" · ")}';
}

/// 왜 1~3위에 없는지 한 문장으로 말한다. 좋고 나쁜 동네를 가르는 말은 쓰지 않는다.
String regionReason(RecommendChatController chat, RecommendedRegion region) {
  final limit = chat.answers.commuteMinutes!;
  final average = region.detail?.commute.averageMinutes;
  final shown = chat.visibleRegions;
  if (shown.contains(region)) {
    return '지금 추천한 동네예요. 자세한 내용은 추천 카드에서 볼 수 있어요.';
  }
  if (chat.unverifiedRegions.contains(region)) {
    return '길을 찾지 못한 곳이 많아 통근시간을 확인하지 못했어요. 그래서 순위에 넣지 않았어요.';
  }
  if (average != null && average > limit) {
    return '희망한 $limit분보다 ${(average - limit).ceil()}분 더 걸려서 순위에 넣지 않았어요.';
  }
  if (!chat.rankedRegions.contains(region) || shown.isEmpty) {
    return '조건에 맞는 거래가 10건보다 적어서 지금 목록에는 없어요.';
  }
  final comparison = commuteTradeoff(shown.last, region);
  if (comparison != null) return '${shown.last.name}은 $comparison';
  if (region.detail == null || shown.last.detail == null) {
    return '항목별 점수가 없어 순위 차이를 설명하기 어려워요.';
  }
  final (:worse, :better) = compareScores(region, shown.last);
  // 어느 동네와 견줬는지 밝힌다. 동 이름은 모두 '동'으로 끝나 '과'를 쓴다.
  final base = '${shown.length}위 ${shown.last.name}과 견주면, ';
  final but = switch (better) {
    ScoreKind.commute => '통근은 더 짧지만 ',
    ScoreKind.housing => '예산에는 더 잘 맞지만 ',
    ScoreKind.infrastructure => '생활 점수는 더 높지만 ',
    null => '',
  };
  return switch (worse) {
    ScoreKind.commute => '$base$but통근이 더 길어서 순위가 내려갔어요.',
    ScoreKind.housing => '$base$but예산에 맞는 비율이 낮아서 순위가 내려갔어요.',
    ScoreKind.infrastructure => '$base$but생활 점수가 낮아서 순위가 내려갔어요.',
    null => '$base종합 점수가 거의 같아요.',
  };
}

/// 지도에서 누른 동의 순위와 이유. 추천한 마지막 동네와 나란히 견준다.
class RegionReason extends StatelessWidget {
  const RegionReason({super.key, required this.chat, required this.region});
  final RecommendChatController chat;
  final RecommendedRegion region;

  @override
  Widget build(BuildContext context) {
    final shown = chat.visibleRegions;
    final rank = chat.rankedRegions.indexOf(region) + 1;
    final base = shown.isEmpty || shown.contains(region) ? null : shown.last;
    final worse = base == null || rank == 0
        ? null
        : compareScores(region, base).worse;
    final weights = chat.answers.weights;
    final regions = [region, ?base];
    TableRow row(
      String name,
      String Function(RegionDetail detail) text, [
      ScoreKind? kind,
    ]) => TableRow(
      children: [
        _cell(name, style: smallMuted),
        for (final each in regions)
          _cell(
            each.detail == null ? '미확인' : text(each.detail!),
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: each == region && kind != null && kind == worse
                  ? AppColors.warning
                  : AppColors.ink,
            ),
          ),
      ],
    );
    return Semantics(
      container: true,
      liveRegion: true,
      child: Container(
        padding: const EdgeInsets.all(14),
        decoration: BoxDecoration(
          color: AppColors.selectedCard,
          border: Border.all(color: AppColors.rule),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Wrap(
              spacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                KoText(
                  region.name,
                  style: const TextStyle(
                    fontSize: 17,
                    fontWeight: FontWeight.w800,
                    color: AppColors.ink,
                  ),
                ),
                Text(region.district, style: smallMuted),
                Text(
                  rank == 0 ? '순위 밖' : chat.rankText(rank),
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w800,
                    color: AppColors.green,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            KoText(
              regionReason(chat, region),
              style: const TextStyle(fontSize: 14.5, height: 1.6),
            ),
            const SizedBox(height: 8),
            Table(
              columnWidths: const {0: FlexColumnWidth(1.15)},
              defaultVerticalAlignment: TableCellVerticalAlignment.middle,
              border: const TableBorder(
                horizontalInside: BorderSide(color: AppColors.line),
              ),
              children: [
                if (base != null)
                  TableRow(
                    children: [
                      const SizedBox.shrink(),
                      _cell(region.name, style: _head),
                      _cell('${shown.length}위 ${base.name}', style: _head),
                    ],
                  ),
                row(
                  '평균 통근',
                  (detail) => switch (detail.commute.averageMinutes) {
                    final minutes? => '${minutes.round()}분',
                    null => '미확인',
                  },
                  ScoreKind.commute,
                ),
                if (weights.housing > 0)
                  row(
                    '예산에 맞는 비율',
                    (detail) => _score(detail, ScoreKind.housing, '%'),
                    ScoreKind.housing,
                  ),
                if (weights.infrastructure > 0)
                  row(
                    '생활 점수',
                    (detail) => _score(detail, ScoreKind.infrastructure, '점'),
                    ScoreKind.infrastructure,
                  ),
                row('보증금 / 월세 (만\u00A0원)', _price),
              ],
            ),
            const SizedBox(height: 8),
            KoText(
              regions.sourceNote,
              style: const TextStyle(fontSize: 12, color: AppColors.muted),
            ),
          ],
        ),
      ),
    );
  }

  static Widget _cell(String text, {required TextStyle style}) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 3),
    child: KoText(text, style: style),
  );
}

String _score(RegionDetail detail, ScoreKind kind, String unit) =>
    switch (detail.scores[kind]) {
      final score? => '${score.round()}$unit',
      null => '미확인',
    };

String _price(RegionDetail detail) => [
  for (final won in [detail.depositWon, detail.rentWon])
    won == null ? '미확인' : manwonText(won),
].join(' / ');

const _head = TextStyle(
  fontSize: 13,
  fontWeight: FontWeight.w800,
  color: AppColors.deepGreen,
);
