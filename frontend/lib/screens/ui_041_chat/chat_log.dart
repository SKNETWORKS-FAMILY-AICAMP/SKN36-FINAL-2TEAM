import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../platform/landing_motion.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/speech_bubble.dart';
import 'life_type_card.dart';
import 'manual_card.dart';
import 'recommend_chat_controller.dart';
import 'results_section.dart';
import 'review_card.dart';

/// 대화 말풍선과, 지금 차례에 맞는 카드(생각하는 모습·직접 입력·확인 카드·결과).
class ChatLog extends StatefulWidget {
  const ChatLog({super.key, required this.chat, required this.onAction});

  final RecommendChatController chat;
  final ValueChanged<MessageAction> onAction;

  @override
  State<ChatLog> createState() => _ChatLogState();
}

class _ChatLogState extends State<ChatLog> {
  final _scroll = ScrollController();
  final _viewKey = GlobalKey();
  final _lastAskedKey = GlobalKey();
  final _latestKey = GlobalKey();
  final _cardKey = GlobalKey();
  final _reviewKey = GlobalKey<ReviewCardState>();
  final _submitKey = GlobalKey();
  bool _showsReviewBar = false;
  late int _messageCount;
  late (bool, bool, bool, bool, RecommendPhase) _card;

  RecommendChatController get chat => widget.chat;

  /// 말풍선 아래의 카드가 다른 것으로 바뀌었는지 견줄 값.
  (bool, bool, bool, bool, RecommendPhase) _cardState() => (
    chat.manual,
    chat.isReviewing,
    chat.isChoosingLifeType,
    chat.isAskingExtraLife,
    chat.phase,
  );

  @override
  void initState() {
    super.initState();
    _messageCount = chat.messages.length;
    _card = _cardState();
    chat.addListener(_onChange);
    _scroll.addListener(_updateReviewBar);
    // 다른 화면에 다녀와도 보던 카드나 결과에서 이어 간다.
    _afterFrame(() => _show(chat.questionsDone ? _cardKey : _latestKey));
  }

  @override
  void dispose() {
    chat.removeListener(_onChange);
    _scroll.dispose();
    super.dispose();
  }

  void _onChange() {
    final talked = chat.messages.length != _messageCount;
    final card = _cardState();
    final cardChanged = card != _card;
    _messageCount = chat.messages.length;
    _card = card;
    setState(() {});
    _afterFrame(() {
      // 순서 조절처럼 대화가 늘지 않은 변화에는 화면을 움직이지 않는다.
      if (talked) {
        _showLastTalk();
      } else if (cardChanged) {
        _show(_cardKey);
      }
      _updateReviewBar();
    });
  }

  void _afterFrame(VoidCallback action) =>
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) action();
      });

  /// 방금 한 말을 맨 위에 두고 그 아래로 답이 이어지게 한다.
  /// 답이 길어 한 화면에 들어오지 않으면 마지막 답부터 보여 준다.
  void _showLastTalk() {
    final asked = _box(_lastAskedKey);
    final latest = _box(_latestKey);
    if (asked == null || latest == null) return _show(_latestKey);
    final height =
        latest.localToGlobal(Offset(0, latest.size.height)).dy -
        asked.localToGlobal(Offset.zero).dy;
    final fits = height < _scroll.position.viewportDimension * 0.8;
    _show(fits ? _lastAskedKey : _latestKey);
  }

  void _show(GlobalKey key) {
    final target = key.currentContext;
    if (target == null) return;
    Scrollable.ensureVisible(
      target,
      duration: MediaQuery.disableAnimationsOf(context)
          ? Duration.zero
          : const Duration(milliseconds: 280),
      curve: Curves.easeOut,
    );
  }

  RenderBox? _box(GlobalKey key) =>
      key.currentContext?.findRenderObject() as RenderBox?;

  /// 결과를 본 뒤 고칠 때, 맨 아래 추천 버튼이 안 보이면 입력창 위에 같은 버튼을 둔다.
  void _updateReviewBar() {
    var shows = false;
    final button = _box(_submitKey);
    final view = _box(_viewKey);
    if (chat.isEditing && button != null && view != null) {
      final top = button.localToGlobal(Offset.zero, ancestor: view).dy;
      shows = top < 0 || top + button.size.height > view.size.height;
    }
    if (shows != _showsReviewBar) setState(() => _showsReviewBar = shows);
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final side = isMobile ? 12.0 : 28.0;
    final lastAsked = chat.messages.lastIndexWhere((m) => m.fromUser);
    final last = chat.messages.length - 1;
    return Column(
      children: [
        Expanded(
          child: SingleChildScrollView(
            key: _viewKey,
            controller: _scroll,
            padding: EdgeInsets.fromLTRB(side, isMobile ? 16 : 28, side, 24),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final (index, message) in chat.messages.indexed)
                  _Bubble(
                    key: index == last
                        ? _latestKey
                        : index == lastAsked
                        ? _lastAskedKey
                        : null,
                    message: message,
                    isLatest: index == last,
                    isMobile: isMobile,
                    onAction: widget.onAction,
                  ),
                if (chat.busy)
                  chat.isBigThinking
                      ? _BigThinkingView(label: chat.thinkingLabel)
                      : _SmallThinkingBubble(label: chat.thinkingLabel)
                else
                  KeyedSubtree(key: _cardKey, child: _currentCard()),
              ],
            ),
          ),
        ),
        if (_showsReviewBar)
          _ReviewBar(
            chat: chat,
            onSubmit: () => _reviewKey.currentState?.submit(),
          ),
      ],
    );
  }

  Widget _currentCard() {
    if (chat.messages.isEmpty) return const SizedBox.shrink();
    if (chat.manual) {
      return ManualCard(key: ValueKey('manual-${chat.step}'), chat: chat);
    }
    if (!chat.questionsDone || chat.isAskingExtraLife) {
      return const SizedBox.shrink();
    }
    if (chat.isChoosingLifeType) {
      return LifeTypeCard(chat: chat);
    }
    return chat.isReviewing
        ? ReviewCard(key: _reviewKey, chat: chat, submitKey: _submitKey)
        : ResultsSection(chat: chat);
  }
}

/// 처음 긴 이야기를 읽거나 큰 분석을 기다릴 때 가운데에 보여 주는 단지.
class _BigThinkingView extends StatelessWidget {
  const _BigThinkingView({required this.label});
  final String label;

  @override
  Widget build(BuildContext context) {
    final still = MediaQuery.disableAnimationsOf(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 28),
      child: Semantics(
        liveRegion: true,
        child: Column(
          children: [
            Floating(
              isRunning: !still,
              height: 6,
              child: Image.asset(
                'assets/images/danji_map.webp',
                height: 120,
                excludeFromSemantics: true,
              ),
            ),
            const SizedBox(height: 12),
            KoText(
              label,
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w700,
                color: AppColors.deepGreen,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// 짧은 질문과 답이 오갈 때 말풍선 자리에서 작게 보여 주는 생각하는 모습.
class _SmallThinkingBubble extends StatelessWidget {
  const _SmallThinkingBubble({required this.label});
  final String label;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 16),
    child: Semantics(
      liveRegion: true,
      child: Row(
        children: [
          const CircleAvatar(
            radius: 19,
            backgroundColor: AppColors.soft,
            backgroundImage: AssetImage('assets/images/avatar_danji.webp'),
          ),
          const SizedBox(width: 10),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(
              color: AppColors.paper,
              border: Border.all(color: AppColors.line),
              borderRadius: BorderRadius.circular(14),
            ),
            child: KoText(
              label,
              style: const TextStyle(
                fontSize: 14.5,
                fontWeight: FontWeight.w600,
                color: AppColors.muted,
              ),
            ),
          ),
        ],
      ),
    ),
  );
}

class _ReviewBar extends StatelessWidget {
  const _ReviewBar({required this.chat, required this.onSubmit});
  final RecommendChatController chat;
  final VoidCallback onSubmit;

  @override
  Widget build(BuildContext context) {
    final changed = chat.changedItems;
    final more = changed.length > 2 ? ' 외 ${changed.length - 2}개' : '';
    return Container(
      width: double.infinity,
      color: AppColors.notice,
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        alignment: WrapAlignment.end,
        spacing: 10,
        runSpacing: 4,
        children: [
          Semantics(
            liveRegion: true,
            child: KoText(
              changed.isEmpty
                  ? '아직 바꾼 조건이 없어요'
                  : '바꾼 것 · ${changed.take(2).join(', ')}$more',
            ),
          ),
          TextButton(
            onPressed: chat.cancelEditing,
            child: const Text('바꾸지 않고 결과 보기'),
          ),
          FilledButton(onPressed: onSubmit, child: const Text('다시 추천받기')),
        ],
      ),
    );
  }
}

class _Bubble extends StatelessWidget {
  const _Bubble({
    super.key,
    required this.message,
    required this.isLatest,
    required this.isMobile,
    required this.onAction,
  });
  final ChatMessage message;
  final bool isLatest;
  final bool isMobile;
  final ValueChanged<MessageAction> onAction;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      SpeechBubble(
        text: message.text,
        fromUser: message.fromUser,
        speaker: '추천 챗봇',
        avatar: 'assets/images/avatar_danji.webp',
        isLatest: isLatest,
        action: switch (message.action) {
          null => null,
          final action => OutlinedButton(
            onPressed: () => onAction(action),
            child: Text(switch (action) {
              MessageAction.goAssistant => '도우미 챗봇으로 옮기기',
              MessageAction.openPastList => '지난 조건 고르기',
            }),
          ),
        },
      ),
      if (isMobile && message.notedLine != null)
        Padding(
          padding: const EdgeInsets.fromLTRB(48, 0, 8, 12),
          child: KoText(
            message.notedLine!,
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w600,
              color: AppColors.deepGreen,
            ),
          ),
        ),
    ],
  );
}
