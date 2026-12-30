import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/sign_in.dart';
import '../ui_004_mypage/analysis_target.dart';
import '../ui_004_mypage/report_dialog.dart';
import 'excluded_regions.dart';
import 'life_type_dialog.dart';
import 'recommend_chat_controller.dart';
import 'region_card.dart';
import 'review_finance.dart';

/// UI-013 추천 진행과 UI-014 추천 결과.
class ResultsSection extends StatelessWidget {
  const ResultsSection({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) => switch (chat.phase) {
    RecommendPhase.idle => const SizedBox.shrink(),
    RecommendPhase.loading => _Loading(chat: chat),
    RecommendPhase.failed => CardFrame(
      label: '추천을 끝내지 못했어요',
      title: '점수를 계산하다가 멈췄어요',
      children: [
        KoText(chat.failureMessage ?? '입력한 조건은 그대로 있어요. 잠시 뒤 다시 시도해 주세요.'),
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton(onPressed: chat.retry, child: const Text('다시 시도하기')),
            OutlinedButton(
              onPressed: chat.backToReview,
              child: const Text('조건 고치기'),
            ),
          ],
        ),
      ],
    ),
    RecommendPhase.ready => _Results(chat: chat),
  };
}

/// 추천 한 번에 한 장. 마이페이지의 지역 분석에서도 다시 볼 수 있다.
class _ReportButton extends StatelessWidget {
  const _ReportButton({required this.chat});
  final RecommendChatController chat;

  Future<void> _open(BuildContext context) async {
    if (!await ensureMember(context, const MemberOnly.report())) return;
    if (!context.mounted) return;
    final kept = chat.recentsInOrder
        .where((item) => item.id == chat.result?.id)
        .firstOrNull;
    // 계정에 옮기지 않은 추천도 지금 보는 결과로 보고서를 만든다.
    final item = kept ?? chat.current;
    if (item == null) {
      return showNotice(context, '보고서를 만들지 못했어요. 잠시 뒤 다시 눌러 주세요.');
    }
    return showReport(context, AnalysisTarget.mine(item, isKept: kept != null));
  }

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 14),
    child: LayoutBuilder(
      builder: (context, box) {
        final button = FilledButton(
          onPressed: () => _open(context),
          child: const Text('종합 분석 보고서 만들기'),
        );
        const description = KoText(
          '예상 금액, 통근시간, 생활시설, 정책을 A4 한 장에 모아 드려요. PDF로 저장하거나 출력할 수 있어요.',
          style: smallMuted,
        );
        if (box.maxWidth >= 520) {
          return Row(
            children: [
              button,
              const SizedBox(width: 14),
              const Expanded(child: description),
            ],
          );
        }
        return Wrap(
          spacing: 12,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [button, description],
        );
      },
    ),
  );
}

class _Loading extends StatelessWidget {
  const _Loading({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    if (!chat.reportsRecommendStages) {
      return CardFrame(
        label: '추천을 준비하고 있어요',
        title: chat.loadingReason ?? '조건에 맞는 동네를 찾고 있어요',
        children: const [
          Padding(
            padding: EdgeInsets.symmetric(vertical: 8),
            child: Center(child: CircularProgressIndicator()),
          ),
        ],
      );
    }
    return CardFrame(
      label: '예시 자료로 추천을 준비해요',
      title: chat.loadingReason ?? '조건에 맞춰 살펴보고 있어요',
      children: [
        for (final item in RecommendStage.values)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 5),
            child: Row(
              children: [
                SizedBox.square(
                  dimension: 20,
                  child: item.index < chat.stage.index
                      ? const Icon(
                          Icons.check_circle,
                          size: 20,
                          color: AppColors.green,
                        )
                      : item == chat.stage
                      ? const Padding(
                          padding: EdgeInsets.all(2),
                          child: CircularProgressIndicator(strokeWidth: 2.5),
                        )
                      : const Icon(
                          Icons.circle_outlined,
                          size: 20,
                          color: AppColors.rule,
                        ),
                ),
                const SizedBox(width: 10),
                Text(
                  item.label,
                  style: TextStyle(
                    fontWeight: item == chat.stage ? FontWeight.w700 : null,
                  ),
                ),
              ],
            ),
          ),
      ],
    );
  }
}

class _Results extends StatelessWidget {
  const _Results({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final regions = chat.visibleRegions;
    final answers = chat.answers;
    final weights = answers.weights;
    final fixture = chat.result?.usesFixtureData ?? false;
    return CardFrame(
      label: fixture ? '서울 동네 비교' : '서울 동네 비교 · 도곡1동·남현동·신길7동만 실제 자료예요',
      title: '내 조건으로 살펴본 동네',
      children: [
        if (fixture)
          const Padding(
            padding: EdgeInsets.only(bottom: 10),
            child: KoText('시험용 자료로 계산한 결과예요.', style: smallMuted),
          ),
        if (answers.districts.isNotEmpty && regions.isNotEmpty)
          _ScopeSwitch(chat: chat, regions: regions),
        Wrap(
          spacing: 10,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            if (chat.isMember)
              _EligibleSwitch(
                value: chat.onlyEligible,
                onChanged: (_) => chat.toggleOnlyEligible(),
              ),
            OutlinedButton(
              onPressed: chat.startEditing,
              child: const Text('조건·비중 바꾸기'),
            ),
            OutlinedButton(
              onPressed: () =>
                  showLifeTypeDialog(context, chat, initialShowAll: true),
              child: const Text('다른 유형 보기'),
            ),
          ],
        ),
        const SizedBox(height: 10),
        KoText(
          !chat.isMember
              ? '동네 이름과 순위, 종합 점수를 먼저 보여 드려요. 항목별 점수와 가격, 통근시간은 회원가입하면 볼 수 있어요.'
              : chat.onlyEligible
              ? '조건에 맞는 거래가 10건 이상인 동네만 보여요. 점수는 그대로예요.'
              : '희망 통근시간 안에 드는 동네끼리 순위를 매겨요. 예산을 넘는 동네는 빼지 않아요.',
          style: smallMuted,
        ),
        if (_lifeTypeNote(regions) case final note?)
          Padding(padding: const EdgeInsets.only(top: 10), child: KoText(note)),
        const SizedBox(height: 16),
        _Cards(chat: chat, regions: regions),
        if (regions.isNotEmpty) const SizedBox(height: 14),
        if (regions.isNotEmpty) _ReportButton(chat: chat),
        if (regions.isNotEmpty)
          const KoText('실제 매물은 직방, 다방 같은 부동산 앱에서 확인해 주세요.', style: smallMuted),
        if (regions.length < 3) _FewResults(chat: chat, count: regions.length),
        _Excluded(chat: chat),
        if (chat.isMember && chat.unverifiedRegions.isNotEmpty)
          _NoticeLine(
            text:
                '통근시간을 확인하기 어려운 ${chat.unverifiedRegions.length}개 동은 순위에 넣지 않고 따로 두었어요.',
            actions: {'확인 어려운 동 보기': () => _showUnverified(context, chat)},
          ),
        const SizedBox(height: 14),
        KoText(
          [
            '현재 비중 · 주거비 ${weights.housing} / 통근 ${weights.commute} / 생활 ${weights.infrastructure}',
            if (weights.infrastructure > 0 && answers.lifeType != null)
              '생활유형 · ${answers.lifeType!.label} 가중치로 계산했어요.',
            if (chat.isMember)
              '보증금·월세는 신규 월세 계약의 가운데 값이에요. 실제 매물이 아니에요. ${regions.sourceNote}',
          ].join('\n'),
          style: smallMuted,
        ),
        if (chat.financeSummary != null) ...[
          const SizedBox(height: 14),
          Foldout(
            title: '입력한 예산 계산 다시 보기',
            children: [FinanceResult(chat: chat)],
          ),
        ],
        const SizedBox(height: 12),
        OutlinedButton(
          onPressed: () => _askRestart(context, chat),
          child: const Text('처음부터 다시 하기'),
        ),
      ],
    );
  }

  /// 유형을 반영했는지, 그래서 순서가 바뀌었는지 알려 준다.
  String? _lifeTypeNote(List<RecommendedRegion> regions) {
    final lifeType = chat.answers.lifeType;
    if (lifeType == null || chat.answers.weights.infrastructure == 0) {
      return null;
    }
    final groups = lifeType.emphasizedGroups;
    final before = chat.previousRanks;
    final same =
        regions.isNotEmpty &&
        regions.every((r) => before?[r.admCode] == r.overallRank);
    final after = !chat.lifeTypeChanged || before == null
        ? ''
        : same
        ? ' 보이는 동네와 순위는 지난 결과와 같아요. 더 크게 반영하려면 우선순위에서 ‘생활’을 올려 보세요.'
        : ' 지난 결과와 순위가 달라진 동네가 있어요.';
    final detail = groups.isEmpty
        ? '일곱 생활 분류를 고르게 봤어요.'
        : '${withObject(groups.join(', '))} 더 중요하게 봤어요.';
    return '생활유형 ${lifeType.label}에 맞춰 $detail$after';
  }
}

class _Cards extends StatelessWidget {
  const _Cards({required this.chat, required this.regions});
  final RecommendChatController chat;
  final List<RecommendedRegion> regions;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      if (regions.isEmpty) return const SizedBox.shrink();
      final isRow = constraints.maxWidth >= 620;
      List<Widget> buildCards({required bool alignBottom}) => [
        for (final (index, region) in regions.indexed)
          RegionCard(
            key: ValueKey('region-${region.admCode}'),
            chat: chat,
            region: region,
            rank: index + 1,
            alignActionsBottom: alignBottom,
          ),
      ];
      if (!isRow) {
        final cards = buildCards(alignBottom: false);
        return DecoratedBox(
          decoration: const BoxDecoration(
            border: Border.symmetric(
              horizontal: BorderSide(color: AppColors.line),
            ),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final (index, card) in cards.indexed) ...[
                if (index > 0) const Divider(height: 1, color: AppColors.line),
                card,
              ],
            ],
          ),
        );
      }
      final cards = buildCards(alignBottom: true);
      return DecoratedBox(
        decoration: const BoxDecoration(
          border: Border.symmetric(
            horizontal: BorderSide(color: AppColors.line),
          ),
        ),
        child: IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (var i = 0; i < 3; i++) ...[
                if (i > 0)
                  const VerticalDivider(
                    width: 1,
                    thickness: 1,
                    color: AppColors.line,
                  ),
                Expanded(
                  child: i < cards.length ? cards[i] : const SizedBox.shrink(),
                ),
              ],
            ],
          ),
        ),
      );
    },
  );
}

class _EligibleSwitch extends StatelessWidget {
  const _EligibleSwitch({required this.value, required this.onChanged});
  final bool value;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) => Material(
    color: value ? AppColors.selectedCard : AppColors.paper,
    shape: RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(4),
      side: BorderSide(color: value ? AppColors.green : AppColors.buttonBorder),
    ),
    child: InkWell(
      borderRadius: BorderRadius.circular(4),
      onTap: () => onChanged(!value),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            SizedBox(
              height: 36,
              child: FittedBox(
                child: Switch(
                  value: value,
                  activeThumbColor: Colors.white,
                  activeTrackColor: AppColors.green,
                  inactiveThumbColor: AppColors.muted,
                  inactiveTrackColor: AppColors.switchTrack,
                  onChanged: onChanged,
                ),
              ),
            ),
            const SizedBox(width: 6),
            Text(
              '내 조건 안에서만 보기',
              style: TextStyle(
                fontSize: 14,
                fontWeight: FontWeight.w700,
                color: value ? AppColors.deepGreen : AppColors.ink,
              ),
            ),
          ],
        ),
      ),
    ),
  );
}

/// 관심 동네를 골랐을 때 그 안의 순위와 서울 전체 순위를 오간다.
class _ScopeSwitch extends StatelessWidget {
  const _ScopeSwitch({required this.chat, required this.regions});
  final RecommendChatController chat;
  final List<RecommendedRegion> regions;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 14),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SegmentedButton<bool>(
          showSelectedIcon: false,
          segments: [
            ButtonSegment(
              value: false,
              label: const Text('고른 지역 안에서'),
              enabled: !chat.chosenAreaIsEmpty,
            ),
            const ButtonSegment(value: true, label: Text('서울 전체에서')),
          ],
          selected: {!chat.showsChosenArea},
          onSelectionChanged: (values) => chat.showWholeSeoul(values.single),
        ),
        const SizedBox(height: 8),
        KoText(_note, style: smallMuted),
      ],
    ),
  );

  String get _note {
    final chosen = chat.answers.districts;
    if (chat.chosenAreaIsEmpty) {
      return '${_shorten(chosen)} 안에는 지금 조건에 맞는 동네가 없어요. 서울 전체에서 찾은 동네를 보여 드려요.';
    }
    if (!chat.showsChosenArea) {
      return '서울 전체에서 종합 점수가 높은 동네예요. 고른 지역과 같은 방법으로 점수를 매겼어요.';
    }
    final missing = [
      for (final name in chosen)
        if (!regions.any((region) => region.district == name)) name,
    ];
    return '${_shorten(chosen)}${chosen.length > 1 ? '의 동네를 모두 합쳐서' : ' 안에서'} 종합 점수가 높은 ${regions.length}곳이에요.${missing.isEmpty ? '' : ' ${_shorten(missing)}의 동네는 여기에 들지 않았어요.'}';
  }

  static String _shorten(List<String> names) => names.length > 3
      ? '${names.take(3).join('·')} 외 ${names.length - 3}개 구'
      : names.join('·');
}

/// 옅은 바탕에 한 줄 안내와 테두리 버튼.
class _NoticeLine extends StatelessWidget {
  const _NoticeLine({required this.text, required this.actions});
  final String text;
  final Map<String, VoidCallback> actions;

  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    margin: const EdgeInsets.only(top: 12),
    padding: const EdgeInsets.fromLTRB(14, 10, 10, 10),
    decoration: BoxDecoration(
      color: AppColors.notice,
      borderRadius: BorderRadius.circular(4),
    ),
    child: Wrap(
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 8,
      runSpacing: 8,
      children: [
        KoText(text),
        for (final MapEntry(key: label, value: onPressed) in actions.entries)
          OutlinedButton(
            onPressed: onPressed,
            style: OutlinedButton.styleFrom(
              backgroundColor: AppColors.paper,
              minimumSize: const Size(44, 38),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              textStyle: const TextStyle(
                fontFamily: 'Pretendard',
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
              ),
            ),
            child: Text(label),
          ),
      ],
    ),
  );
}

/// 보여 줄 동네가 3곳보다 적을 때. 가짜로 채우지 않고 방법을 알려 준다.
class _FewResults extends StatelessWidget {
  const _FewResults({required this.chat, required this.count});
  final RecommendChatController chat;
  final int count;

  @override
  Widget build(BuildContext context) {
    final wider = chat.isMember ? chat.widerCommute : null;
    final head = count == 0
        ? '지금 조건에 맞는 동네가 없어요.'
        : '지금 조건에 맞는 동네는 $count곳이에요.';
    return _NoticeLine(
      text: wider == null
          ? '$head 희망 통근시간을 늘리면 더 많은 동네를 볼 수 있어요.'
          : '$head 희망 통근시간을 ${wider.$1}분으로 늘리면 ${wider.$2}곳이 더 나와요.',
      actions: {
        if (chat.onlyEligible) '‘내 조건 안에서만 보기’ 끄기': chat.toggleOnlyEligible,
        '희망 통근시간 고치기': chat.startEditing,
      },
    );
  }
}

/// 희망 통근을 넘어 뺀 동(결정 13번). 비회원에게는 수와 목록을 보여 주지 않는다.
class _Excluded extends StatelessWidget {
  const _Excluded({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final limit = chat.answers.commuteMinutes;
    final count = chat.excludedRegions.length;
    if (chat.isMember && count == 0) {
      if (chat.result!.ranked.isEmpty) return const SizedBox.shrink();
      return _NoticeLine(
        text: '살펴본 동이 모두 희망 통근 $limit분 안에 들어와요.',
        actions: {'지도로 보기': () => showExcludedRegions(context, chat)},
      );
    }
    return _NoticeLine(
      text: chat.isMember
          ? '희망 통근 $limit분을 넘어 ${chat.showsChosenArea ? '고른 지역에서 ' : ''}$count개 동을 뺐어요.'
          : '희망 통근 $limit분 안에 드는 동네만 보여 드려요.',
      actions: {
        '희망 시간 바꾸기': chat.startEditing,
        if (chat.isMember) '뺀 동 보기': () => showExcludedRegions(context, chat),
      },
    );
  }
}

Future<void> _showUnverified(
  BuildContext context,
  RecommendChatController chat,
) => showAppDialog<void>(
  context,
  title: '통근시간 확인이 어려운 동',
  children: [
    const KoText(
      '동마다 집이 모인 곳을 최대 5곳 골라, 출근하는 곳까지 대중교통으로 가는 길을 찾아요. 아래 동은 길을 찾지 못한 곳이 많아서 평균 시간을 믿기 어려워요. 그래서 통근시간과 종합 점수를 비워 두었어요.\n\n점수가 낮거나 나쁜 동네라는 뜻은 아니에요.',
      style: dialogText,
    ),
    const SizedBox(height: 10),
    for (final region in chat.unverifiedRegions)
      ValueRow('${region.district} ${region.name}', '통근 미확인'),
  ],
);

enum _Restart { clear, edit }

Future<void> _askRestart(
  BuildContext context,
  RecommendChatController chat,
) async {
  final kept = chat.recentsInOrder.any((item) => item.id == chat.result?.id);
  final choice = await showAppDialog<_Restart>(
    context,
    title: '처음부터 다시 할까요?',
    children: [
      KoText(
        '입력한 조건과 대화, 이 추천 결과가 지워져요.${kept ? ' 이 추천과 보고서는 마이페이지의 ‘내 최근 추천’에 남아요.' : ''}\n\n시간이나 금액만 바꾸고 싶다면 ‘조건만 바꾸기’를 눌러 주세요.',
        style: dialogText,
      ),
    ],
    actions: (context) => [
      OutlinedButton(
        onPressed: () => Navigator.pop(context, _Restart.clear),
        child: const Text('지우고 처음부터'),
      ),
      FilledButton(
        onPressed: () => Navigator.pop(context, _Restart.edit),
        child: const Text('조건만 바꾸기'),
      ),
    ],
  );
  switch (choice) {
    case _Restart.clear:
      await chat.startOver();
    case _Restart.edit:
      chat.startEditing();
    case null:
  }
}
