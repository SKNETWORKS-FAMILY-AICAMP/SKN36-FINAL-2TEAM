import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import 'recommend_chat_controller.dart';

/// 회원의 최근 추천에서 불러올 조건을 고르는 창.
Future<void> showPastConditions(
  BuildContext context,
  RecommendChatController chat,
) async {
  final picked = await showAppDialog<PastRecommendation>(
    context,
    title: '어느 조건을 불러올까요?',
    children: [
      const KoText(
        '고른 추천의 조건을 확인 카드에 채워 드려요. 바로 계산하지 않으니 고친 뒤 추천받을 수 있어요.',
        style: dialogText,
      ),
      const SizedBox(height: 10),
      for (final item in chat.pastChoices)
        Builder(
          builder: (context) => ListTile(
            contentPadding: const EdgeInsets.symmetric(horizontal: 6),
            title: KoText(item.title),
            subtitle: KoText(pastSummary(item), style: smallMuted),
            trailing: const Icon(Icons.chevron_right),
            onTap: () => Navigator.pop(context, item),
          ),
        ),
      if (chat.pastChoices.any((item) => item.isExample))
        const KoText('화면 체험용 예시 추천이 함께 보여요.', style: smallMuted),
    ],
  );
  if (picked != null && context.mounted) {
    await reusePastConditions(context, chat, picked);
  }
}

/// 채운 조건이나 결과가 있으면 바뀐다고 먼저 알리고 불러온다.
/// 마이페이지의 '이 조건 고쳐서 다시 추천받기'도 이 함수를 쓴다.
Future<void> reusePastConditions(
  BuildContext context,
  RecommendChatController chat,
  PastRecommendation item,
) async {
  final agreed =
      !chat.hasProgress ||
      await confirmDialog(
        context,
        title: '이 조건을 불러올까요?',
        message:
            '추천 챗봇의 지금 조건과 대화가 ${withObject(item.title)} 추천받을 때의 조건으로 바뀌어요. 바로 계산하지 않아요. 지난 추천과 보고서는 그대로 남아요.',
        confirm: '조건 불러오기',
      );
  if (!agreed || !context.mounted) return;
  chat.reuse(item);
  context.go(AppRoutes.recommend);
}

String pastSummary(PastRecommendation item) {
  final answers = item.answers;
  return [
    if (item.isPinned) '고정',
    whenMade(item.madeAt),
    '${answers.destination}까지 ${answers.commuteMinutes}분',
    if (answers.field(ConditionKey.deposit).hasValue)
      '보증금 ${formatManwon(answers.depositWon)}',
    if (answers.field(ConditionKey.rent).hasValue)
      '월세 ${formatManwon(answers.rentWon)}',
  ].join(' · ');
}

/// 오늘이면 시각, 아니면 날짜.
String whenMade(DateTime time) {
  final now = DateTime.now();
  if (DateUtils.isSameDay(now, time)) {
    final hour = time.hour % 12 == 0 ? 12 : time.hour % 12;
    final minute = time.minute.toString().padLeft(2, '0');
    return '오늘 ${time.hour < 12 ? '오전' : '오후'} $hour:$minute';
  }
  return '${time.month}월 ${time.day}일';
}
