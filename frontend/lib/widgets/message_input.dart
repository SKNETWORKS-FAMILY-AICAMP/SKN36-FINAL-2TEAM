import 'dart:async';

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
    this.controller,
    this.focusNode,
    this.topAccessory,
  });

  final String hint;

  /// 칸 아래에 늘 보이는 개인정보 안내.
  final String note;

  /// false를 돌려주면(예: 전송 실패) 입력창의 글을 지우지 않고 그대로 남긴다.
  final FutureOr<Object?> Function(String text) onSend;
  final bool isBusy;
  final TextEditingController? controller;
  final FocusNode? focusNode;

  /// 입력창 바로 위에 놓는 예시 문구나 보조 링크.
  final Widget? topAccessory;

  @override
  State<MessageInput> createState() => _MessageInputState();
}

class _MessageInputState extends State<MessageInput> {
  TextEditingController? _ownController;
  FocusNode? _ownFocus;

  TextEditingController get _input =>
      widget.controller ?? (_ownController ??= TextEditingController());
  FocusNode get _focus => widget.focusNode ?? (_ownFocus ??= FocusNode());

  Future<void> _send() async {
    final text = _input.text;
    if (text.trim().isEmpty || widget.isBusy) return;
    _input.clear();
    _focus.requestFocus();
    final result = await widget.onSend(text);
    final shouldClear = result != false;
    if (!shouldClear && mounted && _input.text.isEmpty) {
      _input.value = TextEditingValue(
        text: text,
        selection: TextSelection.collapsed(offset: text.length),
      );
    }
  }

  @override
  void dispose() {
    _ownController?.dispose();
    _ownFocus?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return Padding(
      padding: EdgeInsets.fromLTRB(
        isMobile ? 12 : 28,
        isMobile ? 9 : 11,
        isMobile ? 12 : 28,
        6,
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (widget.topAccessory case final top?) ...[
            top,
            const SizedBox(height: 8),
          ],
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
