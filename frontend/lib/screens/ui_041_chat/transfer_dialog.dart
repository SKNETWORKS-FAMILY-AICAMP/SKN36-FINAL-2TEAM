import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../data/models/conditions.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import 'chat_texts.dart';
import 'recommend_chat_controller.dart';

/// 도우미 챗봇으로 옮기기 전에 무엇을 가져가는지 보여 준다. 확인한 조건만 가져간다.
Future<void> showTransferDialog(
  BuildContext context,
  RecommendChatController chat,
) async {
  final answers = chat.answers;
  final carried = [
    for (final key in ConditionKey.values)
      if (answers.field(key).hasValue && answers.field(key).confirmed) key,
  ];
  final agreed = await showAppDialog<bool>(
    context,
    title: '도우미 챗봇으로 옮길까요?',
    children: [
      const KoText(
        '도우미 챗봇에서 계약·법률·정책·서류·방문 점검을 이어갈 수 있어요. 확인한 정보만 가져가고, 대화 전문과 수입·모은 돈은 가져가지 않아요.',
        style: dialogText,
      ),
      const SizedBox(height: 10),
      if (carried.isEmpty)
        const KoText('가져갈 확인된 정보가 없어요.', style: smallMuted)
      else
        for (final key in carried)
          ValueRow(key.label, describeCondition(key, answers)),
    ],
    actions: (context) => [
      OutlinedButton(
        onPressed: () => Navigator.pop(context, false),
        child: const Text('여기 있기'),
      ),
      FilledButton(
        onPressed: () => Navigator.pop(context, true),
        child: const Text('옮기기'),
      ),
    ],
  );
  if (agreed != true || !context.mounted) return;
  AppScope.of(context).assistant.importFrom(answers);
  context.go(AppRoutes.assistant);
}
