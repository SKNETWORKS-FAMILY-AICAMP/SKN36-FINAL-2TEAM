import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import 'past_conditions.dart';
import 'recommend_chat_controller.dart';

/// 좁은 화면에서 내 조건을 아래에서 올라오는 창으로 연다.
Future<void> showConditionsSheet(
  BuildContext context,
  RecommendChatController chat,
) => showModalBottomSheet<void>(
  context: context,
  isScrollControlled: true,
  // 머리말과 아래 메뉴까지 덮어야 바깥을 눌러 닫을 수 있다.
  useRootNavigator: true,
  showDragHandle: true,
  backgroundColor: AppColors.side,
  builder: (context) => SizedBox(
    height: MediaQuery.sizeOf(context).height * 0.82,
    child: SidePanel(chat: chat),
  ),
);

/// 오른쪽 '내 조건' 패널. 한 줄에 항목 이름 · 값 · 상태를 보여 주고,
/// 방금 바뀌거나 채워진 줄만 1.5초 동안 연한 초록으로 표시한다.
class SidePanel extends StatelessWidget {
  const SidePanel({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) {
      final rows = chat.sidePanelRows;
      return ListView(
        padding: const EdgeInsets.fromLTRB(22, 22, 22, 24),
        children: [
          Wrap(
            alignment: WrapAlignment.spaceBetween,
            crossAxisAlignment: WrapCrossAlignment.center,
            spacing: 8,
            runSpacing: 8,
            children: [
              const CardTitle('내 조건'),
              if (chat.pastChoices.isNotEmpty && !chat.asksToResume)
                OutlinedButton(
                  onPressed: () => showPastConditions(context, chat),
                  child: const Text('지난 조건 불러오기'),
                ),
            ],
          ),
          const SizedBox(height: 10),
          for (final (index, item) in rows.indexed) ...[
            if (index > 0) const Divider(height: 1),
            _SidePanelRow(
              item: item,
              turnId: chat.turnId,
              isFresh: chat.freshRowKeys.contains(item.id),
              previousValue: chat.previousRowValues[item.id],
            ),
          ],
          const SizedBox(height: 14),
          KoText(_guide, style: smallMuted),
        ],
      );
    },
  );

  String get _guide => chat.isReviewing
      ? '가운데 카드에서 고치면 여기도 바로 바뀌어요.'
      : chat.questionsDone
      ? '이 조건으로 추천했어요. 바꾸려면 결과 위의 ‘조건·비중 바꾸기’를 눌러 주세요.'
      : '대화하며 채워져요. 말로 고치거나 마지막 확인 카드에서 고칠 수 있어요.';
}

class _SidePanelRow extends StatelessWidget {
  const _SidePanelRow({
    required this.item,
    required this.turnId,
    required this.isFresh,
    this.previousValue,
  });

  final SidePanelItem item;
  final int turnId;
  final bool isFresh;
  final String? previousValue;

  @override
  Widget build(BuildContext context) {
    final disableAnimations = MediaQuery.disableAnimationsOf(context);
    if (!isFresh) return _content(highlight: 0, showBeforeAfter: false);
    if (disableAnimations) {
      return Semantics(
        liveRegion: true,
        child: _content(highlight: 1, showBeforeAfter: previousValue != null),
      );
    }
    return Semantics(
      liveRegion: true,
      child: TweenAnimationBuilder<double>(
        key: ValueKey('fresh-${item.id}-$turnId'),
        tween: Tween(begin: 1, end: 0),
        duration: const Duration(milliseconds: 1500),
        curve: Curves.easeOut,
        builder: (context, t, _) => _content(
          highlight: t,
          showBeforeAfter: previousValue != null && t > 0.05,
        ),
      ),
    );
  }

  Widget _content({required double highlight, required bool showBeforeAfter}) {
    final background = Color.lerp(
      Colors.transparent,
      AppColors.soft,
      highlight,
    );
    final display = showBeforeAfter && previousValue != null
        ? '$previousValue → ${item.value}'
        : item.value;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: background,
        borderRadius: BorderRadius.circular(4),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 9),
        child: MergeSemantics(
          child: Row(
            children: [
              SizedBox(width: 96, child: KoText(item.label, style: smallMuted)),
              const SizedBox(width: 8),
              Expanded(
                child: KoText(
                  display,
                  style: TextStyle(
                    fontSize: 14.5,
                    height: 1.35,
                    fontWeight: item.filled ? FontWeight.w700 : FontWeight.w400,
                    color: item.filled ? AppColors.ink : AppColors.muted,
                  ),
                ),
              ),
              if (item.confirmed case final done?) ...[
                const SizedBox(width: 6),
                StatusTag(done ? '확인함' : '확인 필요', waiting: !done),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
