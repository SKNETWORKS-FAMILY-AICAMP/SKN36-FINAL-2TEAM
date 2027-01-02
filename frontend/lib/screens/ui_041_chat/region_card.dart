import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/sign_in.dart';
import '../../widgets/card_frame.dart';
import 'commute_view.dart';
import 'recommend_chat_controller.dart';
import 'region_reason.dart';

/// 추천 동네 카드 한 장. 비회원에게는 이름·순위·종합 점수만 보인다(12-23 결정).
class RegionCard extends StatelessWidget {
  const RegionCard({
    super.key,
    required this.chat,
    required this.region,
    required this.rank,
    this.alignActionsBottom = false,
  });

  final RecommendChatController chat;
  final RecommendedRegion region;

  /// 지금 보여 주는 목록 안의 순위.
  final int rank;

  /// 가로 3열에서 아래 버튼 높이를 나란하게 맞출지.
  final bool alignActionsBottom;

  Future<void> _openDetail(BuildContext context) async {
    if (await ensureMember(context, MemberOnly.region(region.name)) &&
        context.mounted) {
      context.go(AppRoutes.mypageRegion(region.admCode));
    }
  }

  @override
  Widget build(BuildContext context) {
    final detail = region.detail;
    final inArea = chat.showsChosenArea;
    return ColoredBox(
      color: rank == 1 ? AppColors.selectedCard : Colors.transparent,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  chat.rankText(rank),
                  style: const TextStyle(
                    fontWeight: FontWeight.w800,
                    color: AppColors.green,
                  ),
                ),
                if (inArea || chat.onlyEligible)
                  Text('서울 전체 ${region.overallRank}위', style: smallMuted),
              ],
            ),
            const SizedBox(height: 5),
            Semantics(
              header: true,
              child: KoText(
                region.name,
                style: const TextStyle(
                  fontSize: 21,
                  fontWeight: FontWeight.w800,
                  color: AppColors.ink,
                ),
              ),
            ),
            Text('서울 ${region.district}', style: smallMuted),
            if (chat.previousRanks case final before?)
              KoText(_rankChange(before), style: _strongSmall),
            const SizedBox(height: 6),
            Row(
              crossAxisAlignment: CrossAxisAlignment.baseline,
              textBaseline: TextBaseline.alphabetic,
              children: [
                Text(
                  '${region.totalScore!.round()}',
                  style: const TextStyle(
                    fontSize: 36,
                    height: 1.2,
                    fontWeight: FontWeight.w800,
                    color: AppColors.deepGreen,
                  ),
                ),
                const SizedBox(width: 6),
                const Text('종합 점수', style: smallMuted),
              ],
            ),
            if (detail != null) ..._details(context, detail),
            if (chat.isMember && rank == 1 && detail != null)
              if (chat.visibleRegions
                      .skip(1)
                      .map((other) => commuteTradeoff(region, other))
                      .nonNulls
                      .firstOrNull
                  case final reason?)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: KoText(reason),
                ),
            if (alignActionsBottom) const Spacer(),
            const SizedBox(height: 14),
            SizedBox(
              width: double.infinity,
              child: FilledButton.tonal(
                onPressed: () => _openDetail(context),
                style: FilledButton.styleFrom(
                  minimumSize: const Size.fromHeight(46),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 10,
                  ),
                ),
                child: Text(
                  detail == null ? '회원가입하고 상세 보기' : '마이페이지에서 상세 보기',
                  textAlign: TextAlign.center,
                ),
              ),
            ),
            const SizedBox(height: 6),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton(
                onPressed: () =>
                    context.go(AppRoutes.assistantPolicy(region.itemId)),
                style: OutlinedButton.styleFrom(
                  backgroundColor: AppColors.paper,
                  minimumSize: const Size.fromHeight(44),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 10,
                  ),
                  textStyle: const TextStyle(
                    fontFamily: 'Pretendard',
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                child: const KoText(
                  '도우미 챗봇에서 정책 알아보기',
                  textAlign: TextAlign.center,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  List<Widget> _details(BuildContext context, RegionDetail detail) {
    final request = chat.answers.request;
    final over = _overBudget(detail, request);
    final given = [
      if (request.depositMaxWon != null) '보증금',
      if (request.rentMaxWon != null) '월세',
    ];
    final kind = detail.isFictional ? '예시' : '대표';
    return [
      const SizedBox(height: 8),
      ScoreBars(scores: detail.scores),
      const SizedBox(height: 12),
      KoText(
        '$kind 보증금 ${formatManwon(detail.depositWon)}\n$kind 월세 ${formatManwon(detail.rentWon)}',
        style: const TextStyle(height: 1.6, fontWeight: FontWeight.w700),
      ),
      if (over.isNotEmpty)
        KoText('${over.join(', ')} 높아요', style: warningText)
      else if (given.isNotEmpty)
        KoText('희망 ${withObject(given.join('·'))} 넘지 않아요', style: _strongSmall),
      const Divider(height: 24),
      CommuteView(commute: detail.commute),
      const Divider(height: 24),
      if (detail.strongest case final kind?)
        KoText('${kind.label} 항목이 종합 점수에 가장 많이 더해진 동네예요.'),
      const SizedBox(height: 6),
      KoText('조건에 맞는 거래 ${detail.matchingTrades}건', style: _strongSmall),
      if (detail.tradesByType.length > 1)
        KoText(
          [
            for (final MapEntry(key: type, value: count)
                in detail.tradesByType.entries)
              '$type $count건',
          ].join(' · '),
          style: smallMuted,
        ),
      if (detail.sizeExcludedTrades > 0)
        KoText('면적 기준이 달라 제외 ${detail.sizeExcludedTrades}건', style: smallMuted),
      KoText(
        detail.isWidened
            ? '시세는 동 안 거래 ${detail.localTrades}건이 적어 주변 500m까지 ${detail.wideTrades}건으로 봤어요'
            : '시세는 동 안 거래 ${detail.localTrades}건으로 봤어요',
        style: smallMuted,
      ),
      const SizedBox(height: 10),
      Row(
        children: [
          const Expanded(child: KoText(commuteCaution, style: smallMuted)),
          IconButton(
            onPressed: () => showCommuteExplanation(context),
            icon: const Icon(Icons.info_outline, size: 19),
            color: AppColors.green,
            tooltip: '${region.name} 통근시간 계산 설명 보기',
          ),
        ],
      ),
    ];
  }

  String _rankChange(Map<String, int?> before) {
    if (!before.containsKey(region.admCode)) return '지난 결과에는 없던 동네예요';
    final old = before[region.admCode];
    return old == region.overallRank
        ? '지난 결과와 순위가 같아요'
        : '서울 전체 순위 $old위 → ${region.overallRank}위';
  }

  /// 예산을 넘는 동은 빼지 않고 얼마나 넘는지 알려 준다.
  static List<String> _overBudget(
    RegionDetail detail,
    RecommendRequest request,
  ) => [
    for (final (name, price, limit) in [
      ('보증금', detail.depositWon, request.depositMaxWon),
      ('월세', detail.rentWon, request.rentMaxWon),
    ])
      if (price != null && limit != null && price > limit)
        '희망 $name보다 ${formatManwon(price - limit)}',
  ];
}

const _strongSmall = TextStyle(
  fontSize: 13.5,
  height: 1.5,
  fontWeight: FontWeight.w700,
  color: AppColors.deepGreen,
);

/// 항목별 점수 막대. 추천 카드와 마이페이지가 함께 쓴다.
class ScoreBars extends StatelessWidget {
  const ScoreBars({super.key, required this.scores});
  final Map<ScoreKind, double> scores;

  @override
  Widget build(BuildContext context) => Column(
    children: [
      for (final kind in ScoreKind.values)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 4),
          child: MergeSemantics(
            child: Row(
              children: [
                SizedBox(
                  width: 46,
                  child: Text(kind.label, style: const TextStyle(fontSize: 13)),
                ),
                Expanded(
                  child: ExcludeSemantics(
                    child: LinearProgressIndicator(
                      value: (scores[kind] ?? 0) / 100,
                      minHeight: 6,
                      borderRadius: BorderRadius.circular(6),
                      backgroundColor: AppColors.track,
                      color: AppColors.green,
                    ),
                  ),
                ),
                SizedBox(
                  width: 32,
                  child: Text(
                    scores[kind] == null ? '–' : '${scores[kind]!.round()}',
                    textAlign: TextAlign.end,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
    ],
  );
}
