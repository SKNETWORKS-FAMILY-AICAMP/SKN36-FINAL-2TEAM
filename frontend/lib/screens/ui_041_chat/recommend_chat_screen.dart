import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../widgets/brand.dart';
import '../../widgets/ko_text.dart';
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
        if (isWide) ...[
          SizedBox(width: 252, child: _GuideRail(chat: chat)),
          const VerticalDivider(width: 1),
        ],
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
  Widget build(BuildContext context) => DecoratedBox(
    decoration: const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: AppColors.chatBackground,
      ),
    ),
    child: Padding(
      padding: const EdgeInsets.fromLTRB(26, 32, 22, 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: LayoutBuilder(
              builder: (context, box) => SingleChildScrollView(
                child: ConstrainedBox(
                  constraints: BoxConstraints(minHeight: box.maxHeight),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const RailTitleWithRays('추천 챗봇'),
                          const SizedBox(height: 8),
                          const KoText(
                            '내게 맞는 서울 동네 찾기',
                            style: TextStyle(
                              fontSize: 16,
                              color: AppColors.muted,
                            ),
                          ),
                          const SizedBox(height: 20),
                          const Divider(),
                          const SizedBox(height: 16),
                          const KoText(
                            '여기서는 동네 추천을 도와드려요',
                            style: TextStyle(
                              fontSize: 18.5,
                              height: 1.48,
                              fontWeight: FontWeight.w800,
                              color: AppColors.deepGreen,
                            ),
                          ),
                          const SizedBox(height: 12),
                          KoText(
                            _storageNotice(chat),
                            style: const TextStyle(fontSize: 14, height: 1.62),
                          ),
                          const SizedBox(height: 20),
                          _Progress(chat: chat),
                          const SizedBox(height: 16),
                        ],
                      ),
                      Center(
                        child: Image.asset(
                          'assets/images/danji_map.webp',
                          height: 220,
                          semanticLabel: '지도를 들고 동네를 찾아 주는 단지',
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
          const Divider(),
          TextButton(
            onPressed: () => context.go(AppRoutes.assistant),
            style: TextButton.styleFrom(
              minimumSize: const Size.fromHeight(50),
              padding: EdgeInsets.zero,
              textStyle: const TextStyle(
                fontFamily: 'Pretendard',
                fontSize: 17,
                fontWeight: FontWeight.w800,
              ),
            ),
            child: const Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [Text('도우미 챗봇'), Icon(Icons.chevron_right)],
            ),
          ),
        ],
      ),
    ),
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
  const _Progress({required this.chat, this.compact = false});
  final RecommendChatController chat;
  final bool compact;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) => Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          chat.progressLabel,
          style: TextStyle(fontSize: compact ? 12 : 15.5),
        ),
        SizedBox(height: compact ? 5 : 10),
        LinearProgressIndicator(
          value: chat.progress,
          minHeight: compact ? 4 : 9,
          borderRadius: BorderRadius.circular(9),
          backgroundColor: AppColors.soft,
          color: AppColors.green,
          semanticsLabel: '진행 정도',
        ),
      ],
    ),
  );
}
