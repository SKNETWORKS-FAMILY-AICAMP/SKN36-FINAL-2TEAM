import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';

// 통근 안내 문구는 결정 14번에서 정한 그대로 쓴다.
const commuteCaution = '동 안 여러 지점에서 계산한 예상 시간이에요. 집 위치에 따라 달라질 수 있어요.';
const commuteExplanation =
    '이 시간은 동 안 대표 지점 최대 5곳에서 평일 오전 8시 30분에 대중교통으로 출발했을 때의 예상 시간입니다. 집 앞 노선, 걷는 길, 경사에 따라 10분 이상 차이 날 수 있습니다. 집을 정한 뒤에는 그 주소로 다시 확인해 주세요.';

Future<void> showCommuteExplanation(BuildContext context) => showInfoDialog(
  context,
  title: '통근시간은 이렇게 계산했어요',
  message: commuteExplanation,
);

/// 통근시간 표시. 숫자 하나로 단정하지 않고 평균과 범위를 함께 보여 준다.
class CommuteView extends StatelessWidget {
  const CommuteView({super.key, required this.commute});
  final CommuteInfo commute;

  @override
  Widget build(BuildContext context) {
    final average = commute.averageMinutes;
    if (!commute.verified || average == null) {
      return const KoText(
        '통근시간 확인 어려움\n길을 찾지 못한 곳이 많아서 시간을 보여 드리지 않아요.',
        style: warningText,
      );
    }
    final within = commute.withinLimitRatio;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text.rich(
          TextSpan(
            text: '${keepWords('평균 통근')} ',
            style: const TextStyle(
              fontSize: 15,
              fontWeight: FontWeight.w700,
              color: AppColors.ink,
            ),
            children: [
              TextSpan(
                text: keepWords('${average.round()}분'),
                style: const TextStyle(
                  fontSize: 23,
                  height: 1.2,
                  fontWeight: FontWeight.w800,
                  color: AppColors.deepGreen,
                ),
              ),
            ],
          ),
          semanticsLabel: '평균 통근 ${average.round()}분',
        ),
        const SizedBox(height: 3),
        KoText(
          commute.hasFewPoints
              ? '출발 지점이 적어 차이를 알기 어려워요'
              : '가장 빠른 곳 ${commute.minMinutes}분 ~ 가장 느린 곳 ${commute.maxMinutes}분',
          style: const TextStyle(
            fontSize: 13.5,
            height: 1.5,
            fontWeight: FontWeight.w700,
          ),
        ),
        KoText(
          '출발 지점 ${commute.foundCount}곳 · 평일 오전 8:30 기준',
          style: smallMuted,
        ),
        KoText(
          within == null
              ? '맞는 거래가 적어서 건물 위치로 출발 지점을 정했어요'
              : '희망 시간 안에 드는 거래 약 ${(within * 100).round()}%',
          style: smallMuted,
        ),
        if (commute.hasWideRange)
          const KoText('지점에 따라 차이가 커요', style: warningText),
        if (commute.mostlyOverLimit)
          const KoText('평균은 희망 시간 안이지만, 절반 넘는 집은 더 걸려요', style: warningText),
      ],
    );
  }
}
