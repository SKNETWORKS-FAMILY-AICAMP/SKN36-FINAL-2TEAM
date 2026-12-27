import 'package:material_ui/material_ui.dart';

import '../../widgets/simple_page.dart';
import 'recommend_chat_controller.dart';

/// 1시간 안에 다시 들어온 비회원에게 먼저 묻는 화면(UI-041, 결정 24번).
/// 같은 기기를 쓰는 다른 사람일 수 있어, 고르기 전에는 내용을 보여 주지 않는다.
class ResumePrompt extends StatelessWidget {
  const ResumePrompt({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) => SimplePage(
    image: 'assets/images/danji_map.webp',
    title: '이전에 입력한 내용이 있어요. 이어서 할까요?',
    message: '입력한 내용은 이어서 하기를 누른 뒤에 보여 드려요. 이 기기에만 최대 1시간 보관돼요. 새로 시작하면 바로 지워지고 되돌릴 수 없어요.',
    actions: [
      FilledButton(onPressed: chat.resume, child: const Text('이어서 하기')),
      OutlinedButton(onPressed: chat.startOver, child: const Text('지우고 새로 시작')),
    ],
  );
}
