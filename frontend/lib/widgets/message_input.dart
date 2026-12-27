import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 대화에 보낼 말을 적는 칸. 두 챗봇이 함께 쓴다.
class MessageInput extends StatefulWidget {
  const MessageInput({
    super.key,
    required this.hint,
    required this.note,
    required this.onSend,
    this.isBusy = false,
  });
  final String hint;

  /// 칸 아래에 늘 보이는 개인정보 안내.
  final String note;
  final ValueChanged<String> onSend;
  final bool isBusy;

  @override
  State<MessageInput> createState() => _MessageInputState();
}

class _MessageInputState extends State<MessageInput> {
  final _input = TextEditingController();
  final _focus = FocusNode();

  void _send() {
    final text = _input.text;
    if (text.trim().isEmpty || widget.isBusy) return;
    _input.clear();
    _focus.requestFocus();
    widget.onSend(text);
  }

  @override
  void dispose() {
    _input.dispose();
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return Padding(
      padding: EdgeInsets.fromLTRB(
        isMobile ? 12 : 28,
        isMobile ? 9 : 13,
        isMobile ? 12 : 28,
        6,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _input,
                  focusNode: _focus,
                  maxLength: 250,
                  onSubmitted: (_) => _send(),
                  textInputAction: TextInputAction.send,
                  style: TextStyle(fontSize: isMobile ? 15 : 17),
                  decoration: InputDecoration(
                    hintText: widget.hint,
                    counterText: '',
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton(
                onPressed: widget.isBusy ? null : _send,
                style: FilledButton.styleFrom(
                  minimumSize: Size(isMobile ? 58 : 80, 50),
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  textStyle: TextStyle(
                    fontFamily: 'Pretendard',
                    fontSize: isMobile ? 15 : 17,
                    fontWeight: FontWeight.w800,
                  ),
                ),
                child: const Text('보내기'),
              ),
            ],
          ),
          const SizedBox(height: 4),
          KoText(
            widget.note,
            style: const TextStyle(fontSize: 12, color: AppColors.muted),
          ),
          const SizedBox(height: 4),
        ],
      ),
    );
  }
}
