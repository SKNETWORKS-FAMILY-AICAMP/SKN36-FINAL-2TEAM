import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/message_input.dart';
import 'past_conditions.dart';
import 'recommend_chat_controller.dart';

/// 추천 챗봇에 답변을 적어 보내는 칸.
/// 입력창 바로 위에 가벼운 예시 문구(누르면 입력창에 채움)와 보조 링크를 둔다.
class ChatComposer extends StatefulWidget {
  const ChatComposer({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  State<ChatComposer> createState() => _ChatComposerState();
}

class _ChatComposerState extends State<ChatComposer> {
  final _controller = TextEditingController();
  final _focus = FocusNode();

  RecommendChatController get chat => widget.chat;

  @override
  void dispose() {
    _controller.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _fillExample(String example) {
    _controller.value = TextEditingValue(
      text: example,
      selection: TextSelection.collapsed(offset: example.length),
    );
    _focus.requestFocus();
  }

  Future<bool> _send(BuildContext context, String text) async {
    final accepted = await chat.send(text);
    if (!accepted && context.mounted) {
      showNotice(context, '개인정보는 대화에 남기지 않았어요. 역이나 동 이름처럼 넓은 범위로 말씀해 주세요.');
      return true;
    }
    return !chat.lastSendFailed;
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) {
      final showHelper =
          !chat.inBudgetLab &&
          (!chat.questionsDone || chat.isAskingExtraLife) &&
          !chat.manual &&
          !chat.asksToResume;
      return MessageInput(
        controller: _controller,
        focusNode: _focus,
        hint: '편하게 말씀해 주세요',
        note: '이름, 전화번호, 자세한 집 주소는 쓰지 마세요.',
        isBusy: chat.busy,
        onSend: (text) => _send(context, text),
        topAccessory: showHelper
            ? _ComposerSuggestions(chat: chat, onExampleTap: _fillExample)
            : null,
      );
    },
  );
}

class _ComposerSuggestions extends StatelessWidget {
  const _ComposerSuggestions({required this.chat, required this.onExampleTap});

  final RecommendChatController chat;
  final ValueChanged<String> onExampleTap;

  @override
  Widget build(BuildContext context) {
    final examples = chat.examples.take(3).toList();
    final skip = chat.currentSkipLabel;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (examples.isNotEmpty)
          Wrap(
            spacing: 6,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              const Padding(
                padding: EdgeInsets.only(right: 2),
                child: Text(
                  '이렇게 말해도 돼요',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                    color: AppColors.muted,
                  ),
                ),
              ),
              for (final example in examples)
                _ExamplePill(
                  text: example,
                  enabled: !chat.busy,
                  onTap: () => onExampleTap(example),
                ),
            ],
          ),
        const SizedBox(height: 4),
        Wrap(
          spacing: 4,
          runSpacing: 2,
          children: [
            if (chat.isAskingAgain)
              _SmallLink(
                label: '그대로 둘게요',
                onPressed: chat.busy ? null : chat.keepAnswer,
              )
            else if (skip != null)
              _SmallLink(
                label: skip,
                onPressed: chat.busy ? null : chat.skipQuestion,
              ),
            if (!chat.isAskingExtraLife)
              _SmallLink(
                label: '직접 입력하기',
                onPressed: chat.busy ? null : chat.openManual,
              ),
            if (chat.canGoBack)
              _SmallLink(
                label: '이전 질문',
                onPressed: chat.busy ? null : chat.goToPreviousQuestion,
              ),
            if (chat.pastChoices.isNotEmpty)
              _SmallLink(
                label: '지난 조건 불러오기',
                onPressed: chat.busy
                    ? null
                    : () => showPastConditions(context, chat),
              ),
          ],
        ),
      ],
    );
  }
}

class _ExamplePill extends StatelessWidget {
  const _ExamplePill({
    required this.text,
    required this.enabled,
    required this.onTap,
  });

  final String text;
  final bool enabled;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    enabled: enabled,
    label: '예시 입력: $text',
    child: Material(
      color: AppColors.soft,
      borderRadius: BorderRadius.circular(4),
      child: InkWell(
        borderRadius: BorderRadius.circular(4),
        onTap: enabled ? onTap : null,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
          child: KoText(
            text,
            style: const TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w600,
              color: AppColors.deepGreen,
            ),
          ),
        ),
      ),
    ),
  );
}

class _SmallLink extends StatelessWidget {
  const _SmallLink({required this.label, required this.onPressed});
  final String label;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) => TextButton(
    onPressed: onPressed,
    style: TextButton.styleFrom(
      minimumSize: const Size(44, 34),
      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      foregroundColor: AppColors.muted,
      textStyle: const TextStyle(
        fontFamily: 'Pretendard',
        fontSize: 12.5,
        fontWeight: FontWeight.w700,
      ),
    ),
    child: Text(label),
  );
}
