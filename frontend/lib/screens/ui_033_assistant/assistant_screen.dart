import 'package:flutter/rendering.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/message_input.dart';
import '../../widgets/side_rail.dart';
import '../../widgets/speech_bubble.dart';
import 'assistant_controller.dart';
import 'contract_card.dart';
import 'documents_card.dart';
import 'help_parts.dart';
import 'help_side.dart';
import 'legal_card.dart';
import 'policy_card.dart';
import 'visit_card.dart';

/// UI-033 도우미 챗봇. 넓으면 할 일·대화·근거 세 열, 좁으면 대화만 보이고
/// 할 일은 위쪽 메뉴로, 근거는 아래에서 올라오는 창으로 연다.
class AssistantScreen extends StatefulWidget {
  const AssistantScreen({super.key, this.task, this.itemId});

  /// 주소로 바로 연 일.
  final HelpTask? task;

  /// 추천 카드에서 넘어온 동네(결정 20번).
  final String? itemId;

  @override
  State<AssistantScreen> createState() => _AssistantScreenState();
}

class _AssistantScreenState extends State<AssistantScreen> {
  AssistantController? _assistant;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final assistant = AppScope.of(context).assistant;
    if (_assistant == assistant) return;
    _assistant = assistant;
    _openFromAddress();
  }

  @override
  void didUpdateWidget(AssistantScreen old) {
    super.didUpdateWidget(old);
    if (old.task != widget.task || old.itemId != widget.itemId) {
      _openFromAddress();
    }
  }

  /// 화면을 그리는 도중에 상태를 바꾸지 않도록 다음 차례로 미룬다.
  void _openFromAddress() => WidgetsBinding.instance.addPostFrameCallback((_) {
    if (!mounted) return;
    final assistant = _assistant!;
    if (widget.itemId case final id?) {
      assistant.openRegionPolicy(id);
    } else if (widget.task case final task? when task != assistant.task) {
      assistant.open(task);
    } else {
      assistant.start();
    }
  });

  Future<void> _send(String text) async {
    final assistant = _assistant!;
    final result = await assistant.send(text);
    if (!mounted) return;
    switch (result) {
      case SendResult.sent:
        break;
      case SendResult.private:
        showNotice(context, privateNotice);
      case SendResult.askRecommend:
        final agreed = await confirmDialog(
          context,
          title: '추천 챗봇으로 옮길까요?',
          message: '추천 챗봇에 있던 조건을 그대로 이어가요. 여기서 조건을 고치거나 지우지 않아요.',
          confirm: '옮기기',
          cancel: '여기 있기',
        );
        if (!mounted) return;
        agreed ? context.go(AppRoutes.recommend) : assistant.stayHere();
    }
  }

  @override
  Widget build(BuildContext context) {
    final assistant = _assistant!;
    final width = MediaQuery.sizeOf(context).width;
    final isMobile = width < Breakpoints.mobile;
    final isWide = width >= Breakpoints.wide;
    return ListenableBuilder(
      listenable: Listenable.merge([assistant, AppScope.of(context).auth]),
      builder: (context, _) {
        final conversation = Column(
          children: [
            if (!isWide) _TopBar(assistant: assistant),
            Expanded(
              child: _HelpLog(
                assistant: assistant,
                onShowSide: isMobile
                    ? () => showHelpSide(context, assistant)
                    : null,
              ),
            ),
            // 점검표는 대화를 접고 가운데 칸을 모두 쓴다.
            if (assistant.task != HelpTask.visit) ...[
              const Divider(),
              MessageInput(
                hint: '도움받고 싶은 일을 말씀해 주세요',
                note: '개인정보와 실제 계약서는 입력하지 마세요. 대화는 새로고침하면 사라져요.',
                onSend: _send,
              ),
            ],
          ],
        );
        if (isMobile) return conversation;
        return Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (isWide) _Rail(assistant: assistant),
            Expanded(child: conversation),
            const VerticalDivider(width: 1),
            SizedBox(
              width: isWide ? 360 : 300,
              child: Material(
                color: AppColors.side,
                child: HelpSide(assistant: assistant),
              ),
            ),
          ],
        );
      },
    );
  }
}

/// 넓은 화면의 왼쪽 메뉴.
class _Rail extends StatelessWidget {
  const _Rail({required this.assistant});
  final AssistantController assistant;

  @override
  Widget build(BuildContext context) => ChatSideRail(
    title: '도우미 챗봇',
    subtitle: '한지와 차근차근 준비해요',
    mascot: SideRailMascotKind.hanji,
    mascotSemanticLabel: '체크리스트를 들고 준비를 도와주는 한지',
    bottomLabel: '추천 챗봇',
    onBottomTap: () => context.go(AppRoutes.recommend),
    bodyBuilder: (context, m) => Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(height: SideRailMetrics.clamp(8, 0.014 * m.windowHeight, 13)),
        for (final (index, task) in HelpTask.values.indexed) ...[
          if (index > 0) const SizedBox(height: 2),
          _RailMenuButton(assistant: assistant, task: task, metrics: m),
        ],
      ],
    ),
  );
}

class _RailMenuButton extends StatefulWidget {
  const _RailMenuButton({
    required this.assistant,
    required this.task,
    required this.metrics,
  });

  final AssistantController assistant;
  final HelpTask task;
  final SideRailMetrics metrics;

  @override
  State<_RailMenuButton> createState() => _RailMenuButtonState();
}

class _RailMenuButtonState extends State<_RailMenuButton> {
  bool _hovered = false;
  bool _focusHighlight = false;

  @override
  Widget build(BuildContext context) {
    final isOn = widget.assistant.task == widget.task;
    final m = widget.metrics;
    final lineHeight = m.midSize * 1.45;
    final fill = isOn
        ? AppColors.railMenuSelected
        : (_hovered ? AppColors.railMenuHover : Colors.transparent);
    return Semantics(
      button: true,
      selected: isOn,
      label: widget.task.title,
      excludeSemantics: true,
      onTap: () => widget.assistant.open(widget.task),
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        onEnter: (_) => setState(() => _hovered = true),
        onExit: (_) => setState(() => _hovered = false),
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: () => widget.assistant.open(widget.task),
          child: FocusableActionDetector(
            onShowFocusHighlight: (value) =>
                setState(() => _focusHighlight = value),
            actions: <Type, Action<Intent>>{
              ActivateIntent: CallbackAction<ActivateIntent>(
                onInvoke: (_) => widget.assistant.open(widget.task),
              ),
              // 웹에서는 Enter가 ButtonActivateIntent로 온다.
              ButtonActivateIntent: CallbackAction<ButtonActivateIntent>(
                onInvoke: (_) => widget.assistant.open(widget.task),
              ),
            },
            child: DecoratedBox(
              position: DecorationPosition.foreground,
              decoration: _focusHighlight
                  ? BoxDecoration(
                      borderRadius: BorderRadius.circular(4),
                      border: Border.all(color: AppColors.green, width: 2),
                    )
                  : const BoxDecoration(),
              child: DecoratedBox(
                decoration: BoxDecoration(
                  color: fill,
                  borderRadius: BorderRadius.circular(4),
                ),
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 7,
                  ),
                  child: ConstrainedBox(
                    constraints: BoxConstraints(minHeight: lineHeight),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: Text(
                        '${widget.task.short}${widget.task.verb}',
                        style: sideRailTextStyle(
                          fontSize: m.midSize,
                          height: 1.45,
                          fontWeight: isOn ? FontWeight.w800 : FontWeight.w700,
                          color: isOn
                              ? AppColors.railMenuSelectedText
                              : AppColors.railMenuText,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _MenuButton extends StatelessWidget {
  const _MenuButton({
    required this.assistant,
    required this.task,
    this.isSmall = false,
  });
  final AssistantController assistant;
  final HelpTask task;

  /// 좁은 화면의 위쪽 메뉴인지.
  final bool isSmall;

  @override
  Widget build(BuildContext context) {
    final isOn = assistant.task == task;
    final mark = BorderSide(
      color: isOn ? AppColors.green : Colors.transparent,
      width: 3,
    );
    return Semantics(
      button: true,
      selected: isOn,
      label: task.title,
      excludeSemantics: true,
      onTap: () => assistant.open(task),
      child: Material(
        color: isOn ? AppColors.soft : Colors.transparent,
        shape: isSmall ? Border(bottom: mark) : Border(left: mark),
        child: InkWell(
          onTap: () => assistant.open(task),
          child: Padding(
            padding: isSmall
                ? const EdgeInsets.symmetric(vertical: 11)
                : const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
            child: Text(
              isSmall ? task.short : '${task.short}${task.verb}',
              textAlign: isSmall ? TextAlign.center : null,
              style: TextStyle(
                fontSize: isSmall ? 14 : 17,
                fontWeight: isOn ? FontWeight.w800 : FontWeight.w500,
                color: isOn ? AppColors.deepGreen : AppColors.text,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// 좁은 화면에서 대화 위에 놓는 이름과 메뉴.
class _TopBar extends StatelessWidget {
  const _TopBar({required this.assistant});
  final AssistantController assistant;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return Material(
      color: AppColors.side,
      shape: const Border(bottom: BorderSide(color: AppColors.rule)),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 0),
        child: Column(
          children: [
            Row(
              children: [
                const CircleAvatar(
                  radius: 17,
                  backgroundColor: AppColors.soft,
                  backgroundImage: AssetImage(
                    'assets/images/avatar_hanji.webp',
                  ),
                ),
                const SizedBox(width: 9),
                const Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '도우미 챗봇',
                        style: TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w800,
                          color: AppColors.ink,
                        ),
                      ),
                      KoText(
                        '한지와 차근차근 준비해요',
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
                    onPressed: () => showHelpSide(context, assistant),
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 11),
                      textStyle: const TextStyle(
                        fontFamily: 'Pretendard',
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    child: const Text('근거·준비 보기'),
                  )
                else
                  OutlinedButton.icon(
                    onPressed: () => context.go(AppRoutes.recommend),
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
                    label: const Text('추천 챗봇'),
                  ),
              ],
            ),
            const SizedBox(height: 6),
            Row(
              children: [
                for (final task in HelpTask.values)
                  Expanded(
                    child: _MenuButton(
                      assistant: assistant,
                      task: task,
                      isSmall: true,
                    ),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// 대화와 지금 하는 일의 카드.
class _HelpLog extends StatefulWidget {
  const _HelpLog({required this.assistant, required this.onShowSide});
  final AssistantController assistant;
  final VoidCallback? onShowSide;

  @override
  State<_HelpLog> createState() => _HelpLogState();
}

class _HelpLogState extends State<_HelpLog> {
  final _scroll = ScrollController();
  final _askedKey = GlobalKey();
  final _latestKey = GlobalKey();
  final _cardKey = GlobalKey();
  late int _count;
  late Object _card;
  late Object _loaded;
  late GlobalKey _shown = _cardKey;

  AssistantController get assistant => widget.assistant;

  /// 카드가 다른 내용으로 바뀌었는지 견줄 값.
  Object _cardState() => (
    assistant.task,
    assistant.contract.step,
    assistant.contract.mask,
    assistant.policy.selected?.id,
    assistant.legalAnswer,
    assistant.visit.current?.id,
    assistant.visit.current?.stage,
    assistant.visit.current?.isDone,
  );

  /// 늦게 온 자료로 카드가 길어졌는지 견줄 값.
  Object _loadedState() => (
    assistant.policy.list == null,
    assistant.policy.check == null,
    assistant.legalTopics.isEmpty,
  );

  @override
  void initState() {
    super.initState();
    _count = assistant.messages.length;
    _card = _cardState();
    _loaded = _loadedState();
    assistant.addListener(_onChange);
    // 다른 화면에 다녀와도 하던 일에서 이어 간다.
    if (assistant.task != null) _afterFrame(() => _show(_cardKey));
  }

  @override
  void dispose() {
    assistant.removeListener(_onChange);
    _scroll.dispose();
    super.dispose();
  }

  void _onChange() {
    final added = assistant.messages.skip(_count).toList();
    final card = _cardState();
    final loaded = _loadedState();
    final cardChanged = card != _card;
    final loadedChanged = loaded != _loaded;
    _count = assistant.messages.length;
    _card = card;
    _loaded = loaded;
    if (added.isNotEmpty || cardChanged) {
      _shown = assistant.task == HelpTask.visit || added.isEmpty
          ? _cardKey
          : added.any((message) => message.fromUser)
          ? _askedKey
          : _latestKey;
    } else if (!loadedChanged) {
      return;
    }
    // 카드가 짧을 때는 끝까지 내려가지 못하니, 자료가 오면 같은 자리로 다시 간다.
    _afterFrame(() => _show(_shown));
  }

  void _afterFrame(VoidCallback action) =>
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) action();
      });

  void _show(GlobalKey key) {
    // 마지막 말이 사용자의 말이면 그 말이 곧 최근 말이다.
    final target = key.currentContext ?? _latestKey.currentContext;
    final box = target?.findRenderObject();
    if (box == null || !_scroll.hasClients) return;
    // 점검표는 혼자 놓이니 맨 위로, 대화는 위에 조금 띄우고 보여 준다.
    final place = assistant.task == HelpTask.visit
        ? 0.0
        : RenderAbstractViewport.of(box).getOffsetToReveal(box, 0).offset - 14;
    final offset = place.clamp(0.0, _scroll.position.maxScrollExtent);
    MediaQuery.disableAnimationsOf(context)
        ? _scroll.jumpTo(offset)
        : _scroll.animateTo(
            offset,
            duration: const Duration(milliseconds: 280),
            curve: Curves.easeOut,
          );
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final side = isMobile ? 12.0 : 28.0;
    final messages = assistant.task == HelpTask.visit
        ? const <HelpMessage>[]
        : assistant.messages;
    final asked = messages.lastIndexWhere((message) => message.fromUser);
    return SingleChildScrollView(
      controller: _scroll,
      padding: EdgeInsets.fromLTRB(side, isMobile ? 16 : 28, side, 24),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (index, message) in messages.indexed)
            KeyedSubtree(
              key: index == messages.length - 1
                  ? _latestKey
                  : index == asked
                  ? _askedKey
                  : null,
              child: SpeechBubble(
                text: message.text,
                fromUser: message.fromUser,
                speaker: '도우미 한지',
                avatar: 'assets/images/avatar_hanji.webp',
                isLatest: index == messages.length - 1,
              ),
            ),
          KeyedSubtree(key: _cardKey, child: _activeCard()),
        ],
      ),
    );
  }

  Widget _activeCard() => switch (assistant.task) {
    null => _Welcome(assistant: assistant),
    HelpTask.contract => ContractCard(
      assistant: assistant,
      onShowSide: widget.onShowSide,
    ),
    HelpTask.legal => LegalCard(
      key: ValueKey(assistant.legalDraft),
      assistant: assistant,
      onShowSide: widget.onShowSide,
    ),
    HelpTask.policy => PolicyCard(assistant: assistant),
    HelpTask.documents => DocumentsCard(assistant: assistant),
    HelpTask.visit => VisitCard(assistant: assistant),
  };
}

class _Welcome extends StatelessWidget {
  const _Welcome({required this.assistant});
  final AssistantController assistant;

  @override
  Widget build(BuildContext context) => CardFrame(
    label: '오늘은 어떤 준비를 해 볼까요?',
    title: '첫 독립, 혼자 준비하지 마세요',
    children: [
      const KoText('각 버튼에서 예시 자료로 처음부터 끝까지 체험할 수 있어요.', style: helpText),
      const SizedBox(height: 14),
      LinePickList(
        children: [
          for (final task in HelpTask.values)
            LinePickTile(
              title: task.title,
              note: task.description,
              onTap: () => assistant.open(task),
            ),
        ],
      ),
      const SizedBox(height: 14),
      const KoText(
        '법률 답변은 공식 자료로 만든 예시이고, 정책과 서류는 2026년 공식 자료를 정리한 내용이에요. 신청 전에 공식 공고를 확인해 주세요.',
        style: smallMuted,
      ),
    ],
  );
}
