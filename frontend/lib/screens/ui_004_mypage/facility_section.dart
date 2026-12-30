import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/more_section.dart';
import 'analysis_target.dart';

/// 생활 인프라의 일곱 분류 점수.
class FacilitySection extends StatelessWidget {
  const FacilitySection({
    super.key,
    required this.target,
    required this.region,
  });
  final AnalysisTarget target;
  final RecommendedRegion region;

  @override
  Widget build(BuildContext context) {
    final detail = region.detail!;
    final answers = target.answers;
    final wanted = answers.facilities;
    final lifeType = answers.lifeType;
    final life = detail.scores[ScoreKind.infrastructure];
    final emphasized = answers.emphasizedGroups;
    final scores = detail.groupScores;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const CardLabel('생활 인프라 · 7개 분류'),
        const SizedBox(height: 4),
        const CardTitle('이 동네에서 어떤 생활을 할 수 있을까요?'),
        const SizedBox(height: 8),
        KoText(
          lifeType != null
              ? '적용한 생활유형: ${lifeType.label}${wanted.isEmpty ? '' : ' · 말한 시설: ${wanted.join(' · ')}'}'
              : wanted.isEmpty
              ? '꼭 필요한 시설은 정하지 않았어요.'
              : '말한 시설: ${wanted.join(' · ')}',
          style: const TextStyle(fontSize: 14.5),
        ),
        const SizedBox(height: 12),
        Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            color: AppColors.notice,
            borderRadius: BorderRadius.circular(12),
          ),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text('생활 종합 점수', style: TextStyle(fontSize: 14)),
                    KoText(
                      lifeType != null
                          ? '주거비·통근·생활 중 ‘생활’의 세부 내용이에요. ${lifeType.label} 가중치로 계산했어요.'
                          : '주거비·통근·생활 중 ‘생활’의 세부 내용이에요.',
                      style: smallMuted,
                    ),
                  ],
                ),
              ),
              Text(
                life == null ? '미확인' : '${life.round()}점',
                style: const TextStyle(
                  fontSize: 25,
                  fontWeight: FontWeight.w800,
                  color: AppColors.deepGreen,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 16),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(
              detail.isFictional ? '분류별 가상 점수' : '분류별 점수',
              style: smallMuted,
            ),
            const Text('100점 기준', style: smallMuted),
          ],
        ),
        const SizedBox(height: 6),
        LayoutBuilder(
          builder: (context, box) {
            final columns = box.maxWidth >= 720 ? 2 : 1;
            return Wrap(
              spacing: 32,
              children: [
                for (final MapEntry(key: group, value: score) in scores.entries)
                  SizedBox(
                    width: (box.maxWidth - 32 * (columns - 1)) / columns,
                    child: _GroupRow(
                      group: group,
                      score: score,
                      isEmphasized: emphasized.contains(group),
                      facilities: detail.facilities
                          .where((f) => facilityGroups[group]!.contains(f.name))
                          .toList(),
                    ),
                  ),
              ],
            );
          },
        ),
        MoreSection(
          title: '분류별 점수와 생활 종합은 어떻게 다른가요?',
          children: [
            KoText(
              lifeType != null
                  ? '일곱 막대는 생활의 세부 점수예요. ${lifeType.label} 유형의 분류별 가중치(30% 이상 분류는 ‘중요하게 봄’ 표시)로 평균해 생활 종합이 나와요.'
                  : '일곱 막대는 생활의 세부 점수예요. 자료가 있는 시설을 유형별 가중치로 평균한 값이라 단순 평균과는 조금 달라요.',
              style: smallMuted,
            ),
            KoText(
              '자료가 없는 시설은 0점으로 계산하지 않고 같은 분류의 다른 시설에 비중을 나눠 계산했어요. ${detail.isFictional ? '실제 거리·시설 자료로 계산한 결과는 아니에요.' : '가장 가까운 시설까지 걷는 거리로 계산했어요.'}',
              style: smallMuted,
            ),
          ],
        ),
        MoreSection(
          title: '시설 ${detail.facilities.length}종의 세부 점수·개수 보기',
          children: [
            SmallTable(
              head: detail.isFictional
                  ? const ['시설', '예시 개수', '예시 점수']
                  : const ['시설', '동 안의 개수', '점수'],
              rows: [
                for (final facility in detail.facilities)
                  [
                    facilityName(facility.name),
                    facility.count == null ? '자료 준비 중' : '${facility.count}개',
                    facility.score == null
                        ? '미제공'
                        : '${facility.score!.round()}점',
                  ],
              ],
            ),
          ],
        ),
      ],
    );
  }
}

String facilityName(String name) => name == '스터디카페' ? '공부(스터디카페)' : name;

class _GroupRow extends StatelessWidget {
  const _GroupRow({
    required this.group,
    required this.score,
    required this.isEmphasized,
    required this.facilities,
  });
  final String group;
  final double? score;

  /// 선택한 생활유형에서 비중이 30% 이상인 분류인지.
  final bool isEmphasized;
  final List<FacilityInfo> facilities;

  @override
  Widget build(BuildContext context) {
    final missing = [
      for (final facility in facilities)
        if (facility.score == null) facility.name,
    ];
    return MergeSemantics(
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Text(
                  group,
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w700,
                    color: AppColors.ink,
                  ),
                ),
                if (isEmphasized)
                  Container(
                    margin: const EdgeInsets.only(left: 8),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.soft,
                      borderRadius: BorderRadius.circular(4),
                    ),
                    child: const Text(
                      '중요하게 봄',
                      style: TextStyle(
                        fontSize: 12,
                        color: AppColors.deepGreen,
                      ),
                    ),
                  ),
                const Spacer(),
                Text(
                  score == null ? '미확인' : '${score!.round()}점',
                  style: const TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w800,
                    color: AppColors.deepGreen,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            ExcludeSemantics(
              child: LinearProgressIndicator(
                value: (score ?? 0) / 100,
                minHeight: 7,
                borderRadius: BorderRadius.circular(6),
                backgroundColor: AppColors.track,
                color: AppColors.green,
              ),
            ),
            const SizedBox(height: 7),
            KoText(
              [for (final f in facilities) facilityName(f.name)].join(' · '),
              style: smallMuted,
            ),
            if (missing.isNotEmpty)
              KoText(
                '${missing.join('·')} 자료는 준비 중이라 0점으로 계산하지 않고 뺐어요.',
                style: const TextStyle(fontSize: 13, color: AppColors.warning),
              ),
            const SizedBox(height: 10),
            const Divider(color: AppColors.line),
          ],
        ),
      ),
    );
  }
}
