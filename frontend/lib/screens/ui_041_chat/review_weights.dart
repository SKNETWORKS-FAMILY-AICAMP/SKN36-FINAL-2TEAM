import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import 'life_type_dialog.dart';
import 'recommend_chat_controller.dart';

/// 확인 카드의 우선순위 순서 조절(UI-012).
/// 슬라이더와 생활 세부 조절 없이 주거비 / 통근 / 생활 세 줄의 순서를 위아래로 바꾸고,
/// 순위에 따라 비중이 어떻게 들어가는지 보여 준다.
class ReviewWeights extends StatelessWidget {
  const ReviewWeights({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final answers = chat.answers;
    final order = answers.effectivePriorities;
    final lifeType = answers.lifeType;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _LastWeights(chat: chat),
        for (final (index, kind) in order.indexed) ...[
          if (index > 0) const Divider(height: 1),
          _PriorityRow(
            index: index,
            kind: kind,
            weight: priorityRankWeights[index],
            onMoveUp: index > 0 ? () => chat.movePriority(index, -1) : null,
            onMoveDown: index < order.length - 1
                ? () => chat.movePriority(index, 1)
                : null,
          ),
        ],
        const SizedBox(height: 8),
        KoText(
          '1순위 ${priorityRankWeights[0]} · 2순위 ${priorityRankWeights[1]} · 3순위 ${priorityRankWeights[2]} (합계 100) · 희망 통근시간을 넘는 동은 순위와 상관없이 빠져요.',
          style: smallMuted,
        ),
        if (lifeType != null) ...[
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              KoText(
                '선택한 생활유형: ${lifeType.label}',
                style: const TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w700,
                  color: AppColors.deepGreen,
                ),
              ),
              OutlinedButton(
                onPressed: () =>
                    showLifeTypeDialog(context, chat, initialShowAll: true),
                child: const Text('다른 유형 보기'),
              ),
            ],
          ),
        ],
      ],
    );
  }
}

class _PriorityRow extends StatelessWidget {
  const _PriorityRow({
    required this.index,
    required this.kind,
    required this.weight,
    this.onMoveUp,
    this.onMoveDown,
  });

  final int index;
  final ScoreKind kind;
  final int weight;
  final VoidCallback? onMoveUp;
  final VoidCallback? onMoveDown;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 10),
    child: Wrap(
      spacing: 10,
      runSpacing: 8,
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
              decoration: BoxDecoration(
                color: index == 0 ? AppColors.soft : AppColors.notice,
                borderRadius: BorderRadius.circular(4),
              ),
              child: Text(
                '${index + 1}순위',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w800,
                  color: index == 0 ? AppColors.deepGreen : AppColors.ink,
                ),
              ),
            ),
            const SizedBox(width: 10),
            Text(
              kind.label,
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w700,
                color: AppColors.ink,
              ),
            ),
            const SizedBox(width: 10),
            Text(
              '비중 $weight',
              style: const TextStyle(
                fontSize: 14.5,
                fontWeight: FontWeight.w800,
                color: AppColors.deepGreen,
              ),
            ),
          ],
        ),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            OutlinedButton(
              onPressed: onMoveUp,
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(48, 38),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              child: Semantics(
                label: '${kind.label} 위로',
                child: const Text('위로'),
              ),
            ),
            const SizedBox(width: 6),
            OutlinedButton(
              onPressed: onMoveDown,
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(52, 38),
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              child: Semantics(
                label: '${kind.label} 아래로',
                child: const Text('아래로'),
              ),
            ),
          ],
        ),
      ],
    ),
  );
}

/// 회원이 지난번 추천에 쓴 우선순위 순서.
class _LastWeights extends StatelessWidget {
  const _LastWeights({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final last = chat.lastWeights;
    if (!chat.isMember || last == null || chat.isEditing) {
      return const SizedBox.shrink();
    }
    final using = chat.usesLastWeights;
    final orderText = last.priorities.length == 3
        ? describePriorities(last.priorities)
        : '주거비 ${last.weights.housing} / 통근 ${last.weights.commute} / 생활 ${last.weights.infrastructure}';
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.fromLTRB(14, 8, 8, 8),
      decoration: BoxDecoration(
        color: AppColors.notice,
        borderRadius: BorderRadius.circular(11),
      ),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 8,
        children: [
          KoText(
            using
                ? '지난번에 쓴 순서로 시작했어요. 이대로 추천받아도 돼요.'
                : '지난번에는 $orderText 순서로 보셨어요.',
          ),
          TextButton(
            onPressed: using ? chat.dropLastWeights : chat.applyLastWeights,
            child: Text(using ? '새로 맞추기' : '지난번 순서 쓰기'),
          ),
        ],
      ),
    );
  }
}
