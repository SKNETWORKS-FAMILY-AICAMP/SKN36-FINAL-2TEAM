import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/more_section.dart';
import '../ui_041_chat/past_conditions.dart';
import 'analysis_target.dart';
import 'commute_section.dart';
import 'compare_section.dart';
import 'facility_section.dart';
import 'price_section.dart';

/// 지역 분석. 추천받은 동네를 하나씩 보거나 나란히 비교한다.
class RegionAnalysis extends StatefulWidget {
  const RegionAnalysis({super.key, required this.target, this.admCode});
  final AnalysisTarget target;

  /// 추천 카드에서 고르고 온 동네.
  final String? admCode;

  @override
  State<RegionAnalysis> createState() => _RegionAnalysisState();
}

class _RegionAnalysisState extends State<RegionAnalysis> {
  late int _index = _startIndex();
  final _commute = GlobalKey();
  final _price = GlobalKey();
  final _facility = GlobalKey();
  final _policy = GlobalKey();

  /// 동네 수와 같으면 비교 보고서다.
  bool get _isCompare => _index >= widget.target.regions.length;

  int _startIndex() {
    final index = widget.target.regions.indexWhere(
      (region) => region.admCode == widget.admCode,
    );
    return index < 0 ? 0 : index;
  }

  @override
  void didUpdateWidget(RegionAnalysis old) {
    super.didUpdateWidget(old);
    if (old.target.id != widget.target.id || old.admCode != widget.admCode) {
      _index = _startIndex();
    }
  }

  @override
  Widget build(BuildContext context) {
    final target = widget.target;
    final weights = target.answers.weights;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sourceNote(),
        const SizedBox(height: 10),
        _ConditionBanner(target: target),
        const SizedBox(height: 10),
        _RegionTabs(
          target: target,
          selected: _index,
          onPick: (index) => setState(() => _index = index),
        ),
        const SizedBox(height: 24),
        if (_isCompare)
          CompareSection(target: target)
        else
          ..._analysis(target.regions[_index]),
        const Divider(height: 40, color: AppColors.line),
        KoText(
          '${target.isExample ? '인물은 가상이에요.' : '확인한 추천을 읽어 보여 드려요.'} ${target.regions.sourceNote}\n추천 비중: 주거비 ${weights.housing} · 통근 ${weights.commute} · 생활 ${weights.infrastructure}. 실제 집은 계약 전에 주소로 다시 확인해 주세요.',
          style: smallMuted,
        ),
      ],
    );
  }

  Widget _sourceNote() {
    final target = widget.target;
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 10, 12, 10),
      decoration: const BoxDecoration(
        color: AppColors.notice,
        border: Border(left: BorderSide(color: AppColors.green, width: 3)),
      ),
      child: !target.isExample
          ? KoText(
              '${whenMade(target.item.madeAt)}에 받은 추천이에요. 그때의 조건과 값 그대로 보여 드려요.${target.item.isExample ? ' 화면을 체험하기 위한 예시예요.' : ''}',
              style: const TextStyle(fontSize: 14, height: 1.6),
            )
          : Wrap(
              spacing: 14,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const KoText(
                  '아직 추천받은 동네가 없어서 예시를 보여 드려요. 추천을 받으면 내 동네 세 곳이 여기에 나와요.',
                  style: TextStyle(fontSize: 14, height: 1.6),
                ),
                FilledButton(
                  onPressed: () => context.go(AppRoutes.recommend),
                  child: const Text('추천받으러 가기'),
                ),
              ],
            ),
    );
  }

  List<Widget> _analysis(RecommendedRegion region) {
    final target = widget.target;
    final detail = region.detail;
    final title = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        CardLabel('${_index + 1}위 · 서울 ${region.district}'),
        const SizedBox(height: 4),
        Semantics(
          header: true,
          child: KoText(
            '${region.name} 지역 분석',
            style: const TextStyle(
              fontSize: 32,
              height: 1.28,
              letterSpacing: -0.8,
              fontWeight: FontWeight.w800,
              color: AppColors.ink,
            ),
          ),
        ),
        const SizedBox(height: 4),
        KoText(
          '${withObject(target.destination)} 기준으로 본 ${target.isExample ? '가상 추천' : '확인한 추천'}이에요.',
          style: smallMuted,
        ),
      ],
    );
    final score = Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Column(
          children: [
            Text(
              '${region.totalScore?.round() ?? '–'}',
              style: const TextStyle(
                fontSize: 44,
                height: 1.1,
                fontWeight: FontWeight.w800,
                color: AppColors.deepGreen,
              ),
            ),
            const Text('종합 점수 / 100', style: smallMuted),
          ],
        ),
        const SizedBox(width: 22),
        Flexible(
          child: Wrap(
            spacing: 12,
            children: [
              for (final kind in ScoreKind.values)
                Text.rich(
                  TextSpan(
                    text: '${kind.label} ',
                    style: const TextStyle(fontSize: 14),
                    children: [
                      TextSpan(
                        text: '${detail?.scores[kind]?.round() ?? '–'}',
                        style: const TextStyle(
                          fontWeight: FontWeight.w800,
                          color: AppColors.deepGreen,
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ],
    );
    return [
      Wrap(
        alignment: WrapAlignment.spaceBetween,
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 20,
        runSpacing: 14,
        children: [title, score],
      ),
      const SizedBox(height: 14),
      const Divider(color: AppColors.line),
      if (detail == null)
        const Padding(
          padding: EdgeInsets.symmetric(vertical: 24),
          child: KoText('이 동네의 자세한 값을 불러오지 못했어요. 추천을 다시 받으면 볼 수 있어요.'),
        )
      else ...[
        Wrap(
          children: [
            for (final (name, key) in [
              ('통근·지도', _commute),
              ('주거비', _price),
              ('생활시설', _facility),
              ('정책', _policy),
            ])
              TextButton(
                onPressed: () => Scrollable.ensureVisible(
                  key.currentContext!,
                  duration: MediaQuery.disableAnimationsOf(context)
                      ? Duration.zero
                      : const Duration(milliseconds: 300),
                ),
                child: Text(name),
              ),
          ],
        ),
        const Divider(color: AppColors.line),
        _contribution(detail),
        const Divider(height: 34, color: AppColors.line),
        CommuteSection(key: _commute, target: target, region: region),
        const Divider(height: 44, color: AppColors.line),
        PriceSection(key: _price, region: region),
        const Divider(height: 44, color: AppColors.line),
        FacilitySection(key: _facility, target: target, region: region),
        const Divider(height: 44, color: AppColors.line),
        _PolicyLine(key: _policy, target: target, region: region),
      ],
    ];
  }

  Widget _contribution(RegionDetail detail) {
    final weights = widget.target.answers.weights;
    return MoreSection(
      title: '종합 점수가 어떻게 나왔는지 보기',
      children: [
        SmallTable(
          head: const ['항목', '점수', '비중 · 비율', '더한 몫'],
          rows: [
            for (final kind in ScoreKind.values)
              [
                kind.label,
                detail.scores[kind]?.toStringAsFixed(1) ?? '미확인',
                '${weights.of(kind)} · ${(weights.ratio(kind) * 100).toStringAsFixed(1)}%',
                '${detail.contributions[kind]?.toStringAsFixed(1) ?? '–'}점',
              ],
          ],
        ),
        const SizedBox(height: 8),
        KoText(
          '항목 점수 × 비중 ÷ 비중 합계를 더했어요. 표의 소수는 반올림해서 보여요.${detail.strongest == null ? '' : '\n${detail.strongest!.label} 항목이 종합 점수에 가장 많이 더해진 동네예요.'}',
          style: smallMuted,
        ),
      ],
    );
  }
}

/// 추천받을 때의 조건을 그림과 함께 보여 준다.
class _ConditionBanner extends StatelessWidget {
  const _ConditionBanner({required this.target});
  final AnalysisTarget target;

  @override
  Widget build(BuildContext context) {
    final answers = target.answers;
    final example = target.example;
    final isWide =
        MediaQuery.sizeOf(context).width >= Breakpoints.compactHeader;
    return Container(
      decoration: const BoxDecoration(
        gradient: LinearGradient(colors: AppColors.chatBackground),
        border: Border(bottom: BorderSide(color: AppColors.rule)),
      ),
      child: Row(
        children: [
          Image.asset(
            isWide
                ? 'assets/images/report_banner.webp'
                : 'assets/images/danji_map.webp',
            width: isWide ? 330 : 96,
            excludeFromSemantics: true,
          ),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(12, 18, 14, 18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  CardLabel(example == null ? '내가 확인한 대화 조건' : '가상 인물 · 예시'),
                  const SizedBox(height: 5),
                  KoText(
                    example?.title ?? '내가 확인한 추천 조건',
                    style: TextStyle(
                      fontSize: isWide ? 26 : 19,
                      height: 1.35,
                      fontWeight: FontWeight.w800,
                      color: AppColors.ink,
                    ),
                  ),
                  const SizedBox(height: 4),
                  KoText(
                    example?.description ?? '추천 챗봇에서 확인한 조건과 비중으로 찾은 동네예요.',
                    style: smallMuted,
                  ),
                  const SizedBox(height: 10),
                  Wrap(
                    spacing: 14,
                    runSpacing: 4,
                    children: [
                      for (final text in [
                        '${target.destination}까지 ${target.limit}분',
                        [
                          if (answers.depositWon != null)
                            '보증금 ${formatManwon(answers.depositWon)}',
                          if (answers.rentWon != null)
                            '월세 ${formatManwon(answers.rentWon)}',
                        ].join(' · '),
                        answers.housing.join(', '),
                      ])
                        if (text.isNotEmpty)
                          Container(
                            padding: const EdgeInsets.only(left: 8),
                            decoration: const BoxDecoration(
                              border: Border(
                                left: BorderSide(color: AppColors.rule),
                              ),
                            ),
                            child: KoText(
                              text,
                              style: const TextStyle(fontSize: 14, height: 1.6),
                            ),
                          ),
                    ],
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// 추천받은 동네와 종합 분석 보고서를 고르는 줄.
class _RegionTabs extends StatelessWidget {
  const _RegionTabs({
    required this.target,
    required this.selected,
    required this.onPick,
  });
  final AnalysisTarget target;
  final int selected;
  final ValueChanged<int> onPick;

  @override
  Widget build(BuildContext context) {
    final count = target.regions.length;
    final regions = [
      for (final (index, region) in target.regions.indexed)
        _Tab(
          selected: index == selected,
          onTap: () => onPick(index),
          child: _region(context, region, index + 1),
        ),
    ];
    final report = _Tab(
      selected: selected == count,
      onTap: () => onPick(count),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisAlignment: MainAxisAlignment.center,
              mainAxisSize: MainAxisSize.min,
              children: [
                const KoText('종합 분석 보고서', style: _tabName),
                KoText('${target.countText} · 저장·출력', style: smallMuted),
              ],
            ),
          ),
          const Icon(Icons.bar_chart_rounded, color: AppColors.green, size: 34),
        ],
      ),
    );
    if (MediaQuery.sizeOf(context).width >= Breakpoints.wide) {
      return SizedBox(
        height: 84,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            for (final tab in [...regions, report]) Expanded(child: tab),
          ],
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(
          height: 128,
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [for (final tab in regions) Expanded(child: tab)],
          ),
        ),
        SizedBox(height: 66, child: report),
      ],
    );
  }

  Widget _region(BuildContext context, RecommendedRegion region, int rank) {
    final average = region.detail?.commute.averageMinutes;
    final isWide = MediaQuery.sizeOf(context).width >= Breakpoints.wide;
    final name = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisAlignment: MainAxisAlignment.center,
      mainAxisSize: MainAxisSize.min,
      children: [
        FittedBox(
          fit: BoxFit.scaleDown,
          alignment: Alignment.centerLeft,
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.baseline,
            textBaseline: TextBaseline.alphabetic,
            children: [
              KoText(
                '$rank위',
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w800,
                  color: AppColors.green,
                ),
              ),
              const SizedBox(width: 7),
              Text(region.name, style: _tabName),
            ],
          ),
        ),
        const SizedBox(height: 2),
        FittedBox(
          fit: BoxFit.scaleDown,
          alignment: Alignment.centerLeft,
          child: Text(
            '${region.district} · ${average == null ? '통근 미확인' : '평균 ${average.round()}분'}',
            style: smallMuted,
          ),
        ),
      ],
    );
    final scoreValue = region.totalScore?.round();
    final score = Semantics(
      label: '종합 점수 ${scoreValue ?? '미확인'}',
      excludeSemantics: true,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: isWide
            ? CrossAxisAlignment.end
            : CrossAxisAlignment.start,
        children: [
          Text(
            '${scoreValue ?? '–'}',
            style: const TextStyle(
              fontSize: 27,
              height: 1.05,
              fontWeight: FontWeight.w800,
              color: AppColors.deepGreen,
            ),
          ),
          const Text(
            '종합 점수',
            style: TextStyle(fontSize: 11.5, color: AppColors.muted),
          ),
        ],
      ),
    );
    return isWide
        ? Row(
            children: [
              Expanded(child: name),
              const SizedBox(width: 8),
              score,
            ],
          )
        : Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisAlignment: MainAxisAlignment.center,
            children: [name, const SizedBox(height: 4), score],
          );
  }
}

const _tabName = TextStyle(
  fontSize: 20,
  height: 1.3,
  fontWeight: FontWeight.w800,
  color: AppColors.ink,
);

class _Tab extends StatelessWidget {
  const _Tab({
    required this.selected,
    required this.onTap,
    required this.child,
  });
  final bool selected;
  final VoidCallback onTap;
  final Widget child;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: Material(
      color: selected ? AppColors.soft : Colors.transparent,
      shape: Border(
        bottom: BorderSide(
          color: selected ? AppColors.green : AppColors.rule,
          width: selected ? 4 : 1,
        ),
        right: const BorderSide(color: AppColors.line),
      ),
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12),
          child: child,
        ),
      ),
    ),
  );
}

/// 이 동네를 들고 도우미 챗봇의 정책 찾기로 간다.
class _PolicyLine extends StatelessWidget {
  const _PolicyLine({super.key, required this.target, required this.region});
  final AnalysisTarget target;
  final RecommendedRegion region;

  @override
  Widget build(BuildContext context) => Wrap(
    alignment: WrapAlignment.spaceBetween,
    crossAxisAlignment: WrapCrossAlignment.center,
    spacing: 20,
    runSpacing: 14,
    children: [
      const Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          CardTitle('독립 준비에 도움이 될 정책이 궁금하다면'),
          SizedBox(height: 4),
          KoText(
            '정책 찾기와 조건 확인은 도우미 챗봇이 도와드려요. 저장한 정책은 ‘내 정보’에 모여요.',
            style: smallMuted,
          ),
        ],
      ),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          OutlinedButton(
            onPressed: () => context.go(AppRoutes.mypageProfile),
            child: const Text('저장한 정책 보기'),
          ),
          FilledButton(
            onPressed: () => context.go(
              target.isExample
                  ? AppRoutes.assistantPolicyList
                  : AppRoutes.assistantPolicy(region.itemId),
            ),
            child: const Text('도우미 챗봇에서 정책 알아보기'),
          ),
        ],
      ),
    ],
  );
}
