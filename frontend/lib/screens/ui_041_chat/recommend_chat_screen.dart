import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/side_rail.dart';
import 'chat_composer.dart';
import 'chat_log.dart';
import 'past_conditions.dart';
import 'recommend_chat_controller.dart';
import 'resume_prompt.dart';
import 'side_panel.dart';
import 'transfer_dialog.dart';

/// UI-041 추천 챗봇. 넓으면 안내·대화·내 조건 세 열, 좁으면 대화만 보이고
/// 옆 칸은 아래에서 올라오는 창으로 연다.
class RecommendChatScreen extends StatefulWidget {
  const RecommendChatScreen({super.key});

  @override
  State<RecommendChatScreen> createState() => _RecommendChatScreenState();
}

class _RecommendChatScreenState extends State<RecommendChatScreen> {
  RecommendChatController? _chat;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final chat = AppScope.of(context).recommendChat;
    if (_chat == chat) return;
    _chat = chat;
    // 첫 화면을 그리는 도중에 상태를 바꾸지 않도록 다음 차례로 미룬다.
    WidgetsBinding.instance.addPostFrameCallback((_) => chat.start());
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: _chat!,
    builder: (context, _) => _chat!.asksToResume
        ? ResumePrompt(chat: _chat!)
        : _buildChat(context, _chat!),
  );

  Widget _buildChat(BuildContext context, RecommendChatController chat) {
    final width = MediaQuery.sizeOf(context).width;
    final isMobile = width < Breakpoints.mobile;
    final isWide = width >= Breakpoints.wide;

    final conversation = Column(
      children: [
        if (!isWide) _ChatTopBar(chat: chat),
        Expanded(
          child: ChatLog(
            chat: chat,
            onAction: (action) => switch (action) {
              MessageAction.goAssistant => showTransferDialog(context, chat),
              MessageAction.openPastList => showPastConditions(context, chat),
            },
          ),
        ),
        const Divider(),
        ChatComposer(chat: chat),
      ],
    );
    if (isMobile) return conversation;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (isWide) _GuideRail(chat: chat),
        Expanded(child: conversation),
        const VerticalDivider(width: 1),
        SizedBox(
          width: isWide ? 360 : 300,
          child: Material(
            color: AppColors.side,
            child: SidePanel(chat: chat),
          ),
        ),
      ],
    );
  }
}

String _storageNotice(RecommendChatController chat) => chat.isMember
    ? '체험 로그인 중이에요. 대화와 추천은 이 화면에서만 유지되고 새로고침하면 사라져요.'
    : chat.keepsOnDevice
    ? '입력한 조건과 추천 결과는 이 기기에만 최대 1시간 보관돼요. 가입하면 같은 조건으로 다시 계산해 저장해 드려요.'
    : '로그인 전 대화와 추천 결과는 저장되지 않아요. 가입하면 같은 조건으로 다시 계산해 저장해 드려요.';

/// 넓은 화면의 왼쪽 안내.
class _GuideRail extends StatelessWidget {
  const _GuideRail({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) => ChatSideRail(
    title: '추천 챗봇',
    subtitle: '내게 맞는 서울 동네 찾기',
    mascot: SideRailMascotKind.danji,
    mascotSemanticLabel: '지도를 들고 동네를 찾아 주는 단지',
    bottomLabel: '도우미 챗봇',
    onBottomTap: () => context.go(AppRoutes.assistant),
    bodyBuilder: (context, m) {
      final h = m.windowHeight;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(height: SideRailMetrics.clamp(9, 0.016 * h, 14)),
          KoText(
            '여기서는 동네 추천을 도와드려요',
            style: sideRailTextStyle(
              fontSize: m.bodySize,
              height: 1.5,
              fontWeight: FontWeight.w700,
              color: AppColors.railScope,
            ),
          ),
          const SizedBox(height: 12),
          KoText(
            _storageNotice(chat),
            style: sideRailTextStyle(
              fontSize: m.smallSize,
              height: 1.55,
              color: AppColors.railNote,
            ),
          ),
          SizedBox(height: 9 + SideRailMetrics.clamp(8, 0.016 * h, 16)),
          _Progress(chat: chat, metrics: m),
        ],
      );
    },
  );
}

/// 좁은 화면에서 대화 위에 놓는 짧은 안내.
class _ChatTopBar extends StatelessWidget {
  const _ChatTopBar({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return DecoratedBox(
      decoration: const BoxDecoration(
        color: AppColors.side,
        border: Border(bottom: BorderSide(color: AppColors.rule)),
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const CircleAvatar(
                  radius: 17,
                  backgroundColor: AppColors.soft,
                  backgroundImage: AssetImage(
                    'assets/images/avatar_danji.webp',
                  ),
                ),
                const SizedBox(width: 9),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '추천 챗봇',
                        style: TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w800,
                          color: AppColors.ink,
                        ),
                      ),
                      KoText(
                        '여기서는 동네 추천을 도와드려요',
                        style: TextStyle(
                          fontSize: 12,
                          color: AppColors.deepGreen,
                        ),
                      ),
                    ],
                  ),
                ),
                if (isMobile)
                  OutlinedButton(
                    onPressed: () => showConditionsSheet(context, chat),
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 11),
                      textStyle: const TextStyle(
                        fontFamily: 'Pretendard',
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    child: const Text('내 조건 보기'),
                  )
                else
                  OutlinedButton.icon(
                    onPressed: () => context.go(AppRoutes.assistant),
                    icon: const Icon(Icons.chevron_right, size: 18),
                    iconAlignment: IconAlignment.end,
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 11),
                      textStyle: const TextStyle(
                        fontFamily: 'Pretendard',
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    label: const Text('도우미 챗봇'),
                  ),
              ],
            ),
            const SizedBox(height: 7),
            KoText(
              _storageNotice(chat),
              style: const TextStyle(
                fontSize: 11.5,
                height: 1.45,
                color: AppColors.muted,
              ),
            ),
            const SizedBox(height: 7),
            _Progress(chat: chat, compact: true),
          ],
        ),
      ),
    );
  }
}

class _Progress extends StatelessWidget {
  const _Progress({required this.chat, this.compact = false, this.metrics});
  final RecommendChatController chat;
  final bool compact;
  final SideRailMetrics? metrics;

  @override
  Widget build(BuildContext context) {
    final m = metrics;
    return ListenableBuilder(
      listenable: chat,
      builder: (context, _) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            chat.progressLabel,
            style: m != null
                ? sideRailTextStyle(
                    fontSize: m.labelSize,
                    height: 1.6,
                    color: AppColors.railProgressText,
                  )
                : TextStyle(fontSize: compact ? 12 : 15.5),
          ),
          SizedBox(height: m != null ? 6 : (compact ? 5 : 10)),
          LinearProgressIndicator(
            value: chat.progress,
            minHeight: m != null ? 8 : (compact ? 4 : 9),
            borderRadius: BorderRadius.circular(m != null ? 6 : 9),
            backgroundColor: m != null
                ? AppColors.railProgressTrack
                : AppColors.soft,
            color: AppColors.green,
            semanticsLabel: '진행 정도',
          ),
        ],
      ),
    );
  }
}
