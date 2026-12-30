import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 대화 한 마디. 두 챗봇이 함께 쓴다.
class SpeechBubble extends StatelessWidget {
  const SpeechBubble({
    super.key,
    required this.text,
    required this.fromUser,
    required this.speaker,
    required this.avatar,
    this.isLatest = false,
    this.action,
  });
  final String text;
  final bool fromUser;
  final String speaker;
  final String avatar;

  /// 가장 최근 말이면 화면 낭독기가 바로 읽는다.
  final bool isLatest;
  final Widget? action;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final textStyle = TextStyle(
      fontSize: isMobile ? 15 : 18,
      height: 1.6,
      color: AppColors.ink,
    );
    if (fromUser) {
      return Padding(
        padding: const EdgeInsets.only(bottom: 18, left: 48),
        child: Align(
          alignment: Alignment.centerRight,
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 15, vertical: 9),
            decoration: BoxDecoration(
              color: AppColors.userBubble,
              borderRadius: BorderRadius.circular(14),
            ),
            child: KoText(text, style: textStyle),
          ),
        ),
      );
    }
    return Padding(
      padding: const EdgeInsets.only(bottom: 20),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          CircleAvatar(
            radius: isMobile ? 15 : 23,
            backgroundColor: AppColors.soft,
            backgroundImage: AssetImage(avatar),
          ),
          SizedBox(width: isMobile ? 10 : 14),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  speaker,
                  style: TextStyle(
                    fontSize: isMobile ? 13 : 16,
                    fontWeight: FontWeight.w800,
                    color: AppColors.deepGreen,
                  ),
                ),
                const SizedBox(height: 6),
                Container(
                  padding: const EdgeInsets.only(left: 12),
                  decoration: const BoxDecoration(
                    border: Border(
                      left: BorderSide(color: AppColors.green, width: 3),
                    ),
                  ),
                  child: Semantics(
                    liveRegion: isLatest,
                    child: KoText(text, style: textStyle),
                  ),
                ),
                if (action case final action?)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: action,
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
