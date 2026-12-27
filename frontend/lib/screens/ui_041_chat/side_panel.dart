import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import 'chat_texts.dart';
import '../../widgets/input_fields.dart';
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

/// 내 조건. 보기만 하고, 고치는 곳은 확인 카드 하나다(12-23 결정).
class SidePanel extends StatelessWidget {
  const SidePanel({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) => ListView(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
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
        const SizedBox(height: 8),
        KoText(_guide, style: smallMuted),
        const SizedBox(height: 12),
        for (final (index, row) in _rows.indexed) ...[
          if (index > 0) const Divider(),
          row,
        ],
      ],
    ),
  );

  String get _guide => chat.isReviewing
      ? '가운데 카드에서 고치면 여기도 바로 바뀌어요.'
      : chat.questionsDone
      ? '이 조건으로 추천했어요. 바꾸려면 결과 위의 ‘조건·비중 바꾸기’를 눌러 주세요.'
      : '대화하며 채워져요. ‘이전 질문’으로 돌아가 바꾸거나, 질문이 끝난 뒤 한 번에 고칠 수 있어요.';

  List<Widget> get _rows {
    final answers = chat.answers;
    final maxRent = chat.plan.maxRentWon;
    return [
      for (final key in ConditionKey.values) ...[
        if (key == ConditionKey.rent && maxRent != null)
          _Row(label: '낼 수 있는 월세', text: formatManwon(maxRent), filled: true),
        _Row(
          label: key.label,
          text: _shorten(describeCondition(key, answers)),
          filled: answers.field(key).hasValue,
          confirmed: answers.field(key).hasValue
              ? answers.field(key).confirmed
              : null,
        ),
      ],
      if (answers.hasSize)
        _Row(label: '전용면적', text: sizeText(answers.size!), filled: true),
      _Row(
        label: '가장 중요한 것',
        text: answers.priority ?? '아직 비어 있어요',
        filled: answers.priority != null,
      ),
    ];
  }

  /// 많이 고르면 앞의 네 개만 보여 준다.
  String _shorten(String text) {
    final items = text.split(', ');
    return items.length > 5
        ? '${items.take(4).join(', ')} 외 ${items.length - 4}개'
        : text;
  }
}

class _Row extends StatelessWidget {
  const _Row({
    required this.label,
    required this.text,
    required this.filled,
    this.confirmed,
  });
  final String label;
  final String text;
  final bool filled;

  /// null이면 확인 표시를 하지 않는다.
  final bool? confirmed;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 11),
    child: MergeSemantics(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          KoText(label, style: smallMuted),
          const SizedBox(height: 3),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: KoText(
                  text,
                  style: TextStyle(
                    fontSize: 15.5,
                    height: 1.45,
                    fontWeight: filled ? FontWeight.w700 : FontWeight.w400,
                    color: filled ? AppColors.ink : AppColors.muted,
                  ),
                ),
              ),
              if (confirmed case final done?)
                StatusTag(done ? '확인함' : '확인 필요', waiting: !done),
            ],
          ),
        ],
      ),
    ),
  );
}
