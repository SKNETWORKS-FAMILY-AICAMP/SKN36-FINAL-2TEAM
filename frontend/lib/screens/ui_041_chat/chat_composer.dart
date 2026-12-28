import 'package:material_ui/material_ui.dart';

import '../../widgets/app_dialog.dart';
import '../../widgets/message_input.dart';
import 'recommend_chat_controller.dart';

/// 추천 챗봇에 답변을 적어 보내는 칸.
class ChatComposer extends StatelessWidget {
  const ChatComposer({super.key, required this.chat});
  final RecommendChatController chat;

  Future<void> _send(BuildContext context, String text) async {
    final accepted = await chat.send(text);
    if (accepted || !context.mounted) return;
    showNotice(context, '개인정보는 대화에 남기지 않았어요. 역이나 동 이름처럼 넓은 범위로 말씀해 주세요.');
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) => MessageInput(
      hint: '편하게 말씀해 주세요',
      note: '이름, 전화번호, 자세한 집 주소는 쓰지 마세요.',
      isBusy: chat.busy,
      onSend: (text) => _send(context, text),
    ),
  );
}
