import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/answers.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/side_rail.dart';
import '../ui_041_chat/past_conditions.dart';
import '../ui_041_chat/recommend_chat_controller.dart';

enum MypageTab {
  analysis('지역 분석', AppRoutes.mypage),
  alerts('알림·일정', AppRoutes.mypageAlerts),
  profile('내 정보', AppRoutes.mypageProfile);

  const MypageTab(this.label, this.path);
  final String label;
  final String path;

  static MypageTab of(String? name) =>
      values.where((tab) => tab.name == name).firstOrNull ?? analysis;
}

/// 마이페이지 메뉴와 내 최근 추천. 넓으면 왼쪽 열, 좁으면 위쪽에 놓는다.
class MypageRail extends StatelessWidget {
  const MypageRail({
    super.key,
    required this.tab,
    required this.chat,
    required this.examples,
    required this.selectedId,
    required this.unread,
    required this.onPick,
    required this.isSide,
    this.recentOpen = true,
    this.onToggleRecent,
  });

  final MypageTab tab;
  final RecommendChatController chat;
  final List<ExampleRecommendation> examples;
  final String? selectedId;
  final int unread;
  final ValueChanged<String> onPick;
  final bool isSide;
  final bool recentOpen;
  final VoidCallback? onToggleRecent;

  @override
  Widget build(BuildContext context) => isSide
      ? _SideMypageRail(
          tab: tab,
          items: _items,
          listTitle: _listTitle,
          selectedId: selectedId,
          unread: unread,
          recentOpen: recentOpen,
          onToggleRecent: onToggleRecent,
          onPick: onPick,
          onPin: (item) => _pin(context, item),
        )
      : _top(context);

  List<_RecentItem> get _items => [
    for (final item in chat.recentsInOrder)
      _RecentItem(
        id: item.id,
        title: item.title,
        note: '${item.answers.destination} ${item.answers.commuteMinutes}분',
        when: whenMade(item.madeAt),
        item: item,
      ),
    if (chat.recentsInOrder.isEmpty)
      for (final example in examples)
        _RecentItem(
          id: example.item.id,
          title: '예시 · ${example.name}',
          note: '${example.item.answers.destination}',
          when: '${example.item.answers.commuteMinutes}분',
        ),
  ];

  String get _listTitle =>
      chat.recentsInOrder.isEmpty ? '추천을 받으면 여기에 모여요' : '내 최근 추천';

  Widget _top(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final goRecommend = tab == MypageTab.analysis;
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 12),
      decoration: const BoxDecoration(
        gradient: LinearGradient(colors: AppColors.chatBackground),
        border: Border(bottom: BorderSide(color: AppColors.rule)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Expanded(child: _TopRailTitle()),
              if (!isMobile)
                OutlinedButton.icon(
                  onPressed: () => context.go(
                    goRecommend ? AppRoutes.recommend : AppRoutes.assistant,
                  ),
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
                  label: Text(goRecommend ? '추천 챗봇' : '도우미 챗봇'),
                ),
            ],
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              for (final each in MypageTab.values)
                Expanded(child: _topMenu(context, each)),
            ],
          ),
          if (tab == MypageTab.analysis) ...[
            const SizedBox(height: 10),
            Text(_listTitle, style: smallMuted),
            const SizedBox(height: 4),
            SizedBox(
              height: 66,
              child: ListView(
                scrollDirection: Axis.horizontal,
                children: [
                  for (final item in _items)
                    SizedBox(width: 206, child: _topRecent(context, item)),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _topMenu(BuildContext context, MypageTab each) {
    final isOn = each == tab;
    return Semantics(
      button: true,
      selected: isOn,
      child: Material(
        color: isOn ? AppColors.soft : Colors.transparent,
        shape: !isOn
            ? null
            : const Border(
                bottom: BorderSide(color: AppColors.green, width: 3),
              ),
        child: InkWell(
          onTap: () => context.go(each.path),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 13),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Flexible(
                  child: Text(
                    each.label,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 15.5,
                      fontWeight: isOn ? FontWeight.w800 : FontWeight.w400,
                      color: isOn ? AppColors.deepGreen : AppColors.text,
                    ),
                  ),
                ),
                if (each == MypageTab.alerts && unread > 0)
                  Padding(
                    padding: const EdgeInsets.only(left: 6),
                    child: CountBadge(unread),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _topRecent(BuildContext context, _RecentItem item) {
    final isOn = item.id == selectedId;
    final past = item.item;
    return Semantics(
      selected: isOn,
      child: Material(
        color: isOn ? AppColors.track : Colors.transparent,
        borderRadius: BorderRadius.circular(8),
        child: InkWell(
          onTap: () => onPick(item.id),
          borderRadius: BorderRadius.circular(8),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(10, 7, 0, 7),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        item.title,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 14,
                          fontWeight: FontWeight.w700,
                          color: AppColors.ink,
                        ),
                      ),
                      Text(
                        '${item.note} · ${item.when}',
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 12,
                          height: 1.5,
                          color: AppColors.muted,
                        ),
                      ),
                    ],
                  ),
                ),
                if (past != null && (isOn || past.isPinned))
                  IconButton(
                    onPressed: () => _pin(context, past),
                    icon: Icon(
                      past.isPinned ? Icons.push_pin : Icons.push_pin_outlined,
                      size: 17,
                    ),
                    color: AppColors.green,
                    tooltip: past.isPinned ? '고정 풀기' : '고정하기',
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Future<void> _pin(BuildContext context, PastRecommendation item) async {
    final done = await chat.pinRecent(item);
    if (!context.mounted) return;
    showNotice(
      context,
      !done
          ? '고정은 5개까지 할 수 있어요. 다른 고정을 먼저 풀어 주세요.'
          : item.isPinned
          ? '고정을 풀었어요. 최근 10개가 넘으면 오래된 것부터 사라져요.'
          : '${item.title} 추천을 고정했어요. 새 추천을 받아도 남아 있어요.',
    );
  }
}

/// 넓은 화면(>= 1000px)의 왼쪽 마이페이지 메뉴.
class _SideMypageRail extends StatefulWidget {
  const _SideMypageRail({
    required this.tab,
    required this.items,
    required this.listTitle,
    required this.selectedId,
    required this.unread,
    required this.recentOpen,
    required this.onToggleRecent,
    required this.onPick,
    required this.onPin,
  });

  final MypageTab tab;
  final List<_RecentItem> items;
  final String listTitle;
  final String? selectedId;
  final int unread;
  final bool recentOpen;
  final VoidCallback? onToggleRecent;
  final ValueChanged<String> onPick;
  final ValueChanged<PastRecommendation> onPin;

  @override
  State<_SideMypageRail> createState() => _SideMypageRailState();
}

class _SideMypageRailState extends State<_SideMypageRail> {
  final _menuScroll = ScrollController();
  final _viewportKey = GlobalKey();

  @override
  void dispose() {
    _menuScroll.dispose();
    super.dispose();
  }

  void _onTapMenu(BuildContext context, MypageTab target) {
    if (target == MypageTab.analysis && widget.tab == MypageTab.analysis) {
      widget.onToggleRecent?.call();
      return;
    }
    context.go(target.path);
  }

  /// Tab으로 초점이 간 메뉴가 캐릭터 뒤에 가려져 있으면 캐릭터 위로 올라오게 굴린다.
  void _revealIfBehindMascot(BuildContext rowContext, double shadeHeight) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_menuScroll.hasClients) return;
      final viewportBox =
          _viewportKey.currentContext?.findRenderObject() as RenderBox?;
      final rowBox = rowContext.findRenderObject() as RenderBox?;
      if (viewportBox == null ||
          rowBox == null ||
          !viewportBox.hasSize ||
          !rowBox.hasSize) {
        return;
      }
      final topLeft = rowBox.localToGlobal(Offset.zero, ancestor: viewportBox);
      final bottom = topLeft.dy + rowBox.size.height;
      final visibleLimit = viewportBox.size.height - (shadeHeight + 2);
      var target = _menuScroll.offset;
      if (bottom > visibleLimit && visibleLimit > 0) {
        target += bottom - visibleLimit;
      } else if (topLeft.dy < 0) {
        target += topLeft.dy;
      } else {
        return;
      }
      final clamped = target.clamp(0.0, _menuScroll.position.maxScrollExtent);
      if ((clamped - _menuScroll.offset).abs() < 0.5) return;
      if (MediaQuery.disableAnimationsOf(context)) {
        _menuScroll.jumpTo(clamped);
      } else {
        _menuScroll.animateTo(
          clamped,
          duration: const Duration(milliseconds: 180),
          curve: Curves.easeOut,
        );
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final window = MediaQuery.sizeOf(context);
    final isAnalysis = widget.tab == MypageTab.analysis;
    return LayoutBuilder(
      builder: (context, constraints) {
        final railHeight = constraints.maxHeight.isFinite
            ? constraints.maxHeight
            : window.height - 76;
        final m = SideRailMetrics.of(window, railHeight);
        final menuHeight = SideRailMetrics.clamp(
          40,
          0.058 * m.windowHeight,
          52,
        );

        return FocusTraversalGroup(
          child: SideRailContainer(
            metrics: m,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                SideRailHeader(
                  metrics: m,
                  title: '마이페이지',
                  titleColor: AppColors.mypageRailTitle,
                  showRays: false,
                ),
                Expanded(
                  child: LayoutBuilder(
                    builder: (context, stackBox) {
                      final availH = stackBox.maxHeight;
                      // 아주 낮은 창(< 600px)에서 자리가 모자라면 캐릭터를 먼저 줄이거나 숨긴다.
                      final rawM = availH >= m.mascotHeight + 80
                          ? m.mascotHeight
                          : math.max(0.0, availH - 80);
                      final effectiveM = rawM < 48 ? 0.0 : rawM;
                      final g = math.min(effectiveM, m.width - 56.0);

                      return Stack(
                        clipBehavior: Clip.none,
                        children: [
                          Positioned.fill(
                            child: ShaderMask(
                              blendMode: BlendMode.dstIn,
                              shaderCallback: (rect) {
                                final h = rect.height;
                                if (h <= 0 || g <= 0) {
                                  return const LinearGradient(
                                    colors: [Colors.black, Colors.black],
                                  ).createShader(rect);
                                }
                                final s1 = ((h - (g + 6)) / h).clamp(0.0, 1.0);
                                final s2 = ((h - 0.42 * g) / h).clamp(s1, 1.0);
                                return LinearGradient(
                                  begin: Alignment.topCenter,
                                  end: Alignment.bottomCenter,
                                  stops: [0.0, s1, s2, 1.0],
                                  colors: const [
                                    Colors.black,
                                    Colors.black,
                                    Colors.transparent,
                                    Colors.transparent,
                                  ],
                                ).createShader(rect);
                              },
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  const ColoredBox(
                                    color: AppColors.mypageRailLine,
                                    child: SizedBox(
                                      height: 1,
                                      width: double.infinity,
                                    ),
                                  ),
                                  Expanded(
                                    key: _viewportKey,
                                    child: ScrollConfiguration(
                                      behavior: ScrollConfiguration.of(context)
                                          .copyWith(scrollbars: false),
                                      child: SingleChildScrollView(
                                        controller: _menuScroll,
                                        physics: const ClampingScrollPhysics(),
                                        padding: EdgeInsets.only(
                                          bottom: g > 0 ? g + 2 : 0,
                                        ),
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.stretch,
                                          children: [
                                            _SideMenuRow(
                                              tab: MypageTab.analysis,
                                              selected: isAnalysis,
                                              height: menuHeight,
                                              bodySize: m.bodySize,
                                              recentOpen: widget.recentOpen,
                                              onTap: () => _onTapMenu(
                                                context,
                                                MypageTab.analysis,
                                              ),
                                              onFocused: (ctx) =>
                                                  _revealIfBehindMascot(ctx, g),
                                            ),
                                            _RecentSection(
                                              open: widget.recentOpen,
                                              windowHeight: m.windowHeight,
                                              title: widget.listTitle,
                                              items: widget.items,
                                              highlightedId: isAnalysis
                                                  ? widget.selectedId
                                                  : null,
                                              onPick: widget.onPick,
                                              onPin: widget.onPin,
                                            ),
                                            _SideMenuRow(
                                              tab: MypageTab.alerts,
                                              selected:
                                                  widget.tab ==
                                                  MypageTab.alerts,
                                              height: menuHeight,
                                              bodySize: m.bodySize,
                                              unread: widget.unread,
                                              onTap: () => _onTapMenu(
                                                context,
                                                MypageTab.alerts,
                                              ),
                                              onFocused: (ctx) =>
                                                  _revealIfBehindMascot(ctx, g),
                                            ),
                                            _SideMenuRow(
                                              tab: MypageTab.profile,
                                              selected:
                                                  widget.tab ==
                                                  MypageTab.profile,
                                              height: menuHeight,
                                              bodySize: m.bodySize,
                                              onTap: () => _onTapMenu(
                                                context,
                                                MypageTab.profile,
                                              ),
                                              onFocused: (ctx) =>
                                                  _revealIfBehindMascot(ctx, g),
                                            ),
                                          ],
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                          if (effectiveM > 0)
                            Positioned(
                              left: 0,
                              right: 0,
                              bottom: 0,
                              height: effectiveM,
                              child: IgnorePointer(
                                child: SideRailMascot(
                                  innerWidth: m.innerWidth,
                                  boxHeight: effectiveM,
                                  kind: isAnalysis
                                      ? SideRailMascotKind.danji
                                      : SideRailMascotKind.hanji,
                                ),
                              ),
                            ),
                        ],
                      );
                    },
                  ),
                ),
                const SizedBox(height: SideRailMetrics.mascotBottomGap),
                SideRailBottomButton(
                  metrics: m,
                  label: isAnalysis ? '추천 챗봇' : '도우미 챗봇',
                  onTap: () => context.go(
                    isAnalysis ? AppRoutes.recommend : AppRoutes.assistant,
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _SideMenuRow extends StatelessWidget {
  const _SideMenuRow({
    required this.tab,
    required this.selected,
    required this.height,
    required this.bodySize,
    required this.onTap,
    required this.onFocused,
    this.unread = 0,
    this.recentOpen,
  });

  final MypageTab tab;
  final bool selected;
  final double height;
  final double bodySize;
  final int unread;
  final bool? recentOpen;
  final VoidCallback onTap;
  final ValueChanged<BuildContext> onFocused;

  @override
  Widget build(BuildContext context) {
    final textColor = selected
        ? AppColors.mypageMenuSelectedText
        : AppColors.text;
    return Semantics(
      button: true,
      selected: selected,
      child: Material(
        color: selected ? AppColors.soft : Colors.transparent,
        child: Builder(
          builder: (rowContext) => InkWell(
            onTap: onTap,
            onFocusChange: (hasFocus) {
              if (hasFocus) onFocused(rowContext);
            },
            child: Container(
              height: height,
              decoration: BoxDecoration(
                border: Border(
                  left: BorderSide(
                    color: selected ? AppColors.green : Colors.transparent,
                    width: 3,
                  ),
                  bottom: const BorderSide(
                    color: AppColors.mypageRailLine,
                    width: 1,
                  ),
                ),
              ),
              padding: const EdgeInsets.symmetric(horizontal: 11),
              child: Row(
                children: [
                  Expanded(
                    child: Row(
                      children: [
                        Flexible(
                          child: Text(
                            tab.label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: sideRailTextStyle(
                              fontSize: bodySize,
                              height: 1.4,
                              fontWeight: selected
                                  ? FontWeight.w700
                                  : FontWeight.w400,
                              color: textColor,
                            ),
                          ),
                        ),
                        if (tab == MypageTab.alerts && unread > 0)
                          Padding(
                            padding: const EdgeInsets.only(left: 5, top: 1),
                            child: _SideCountBadge(unread),
                          ),
                      ],
                    ),
                  ),
                  if (recentOpen != null)
                    AnimatedRotation(
                      turns: recentOpen! ? 0.5 : 0.0,
                      duration: MediaQuery.disableAnimationsOf(context)
                          ? Duration.zero
                          : const Duration(milliseconds: 220),
                      curve: Curves.ease,
                      child: CustomPaint(
                        size: const Size(12, 12),
                        painter: _SmallChevronPainter(textColor),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _SideCountBadge extends StatelessWidget {
  const _SideCountBadge(this.count);
  final int count;

  @override
  Widget build(BuildContext context) => Semantics(
    label: '읽지 않은 알림 $count개',
    excludeSemantics: true,
    child: Container(
      height: 17,
      constraints: const BoxConstraints(minWidth: 17),
      padding: const EdgeInsets.symmetric(horizontal: 4),
      alignment: Alignment.center,
      decoration: BoxDecoration(
        color: AppColors.mypageBadge,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        '$count',
        style: const TextStyle(
          fontFamily: 'Pretendard',
          fontSize: 10,
          height: 1,
          fontWeight: FontWeight.w400,
          color: Colors.white,
          leadingDistribution: TextLeadingDistribution.even,
        ),
      ),
    ),
  );
}

class _RecentSection extends StatefulWidget {
  const _RecentSection({
    required this.open,
    required this.windowHeight,
    required this.title,
    required this.items,
    required this.highlightedId,
    required this.onPick,
    required this.onPin,
  });

  final bool open;
  final double windowHeight;
  final String title;
  final List<_RecentItem> items;
  final String? highlightedId;
  final ValueChanged<String> onPick;
  final ValueChanged<PastRecommendation> onPin;

  @override
  State<_RecentSection> createState() => _RecentSectionState();
}

class _RecentSectionState extends State<_RecentSection> {
  final _scroll = ScrollController();
  bool _atEnd = false;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_checkEnd);
  }

  @override
  void didUpdateWidget(_RecentSection old) {
    super.didUpdateWidget(old);
    if (old.items.length != widget.items.length ||
        old.windowHeight != widget.windowHeight) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _checkEnd());
    }
  }

  @override
  void dispose() {
    _scroll
      ..removeListener(_checkEnd)
      ..dispose();
    super.dispose();
  }

  void _checkEnd() {
    if (!mounted || !_scroll.hasClients) return;
    final pos = _scroll.position;
    final next =
        pos.maxScrollExtent <= 0.5 || pos.pixels >= pos.maxScrollExtent - 1.0;
    if (next != _atEnd) setState(() => _atEnd = next);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    WidgetsBinding.instance.addPostFrameCallback((_) => _checkEnd());
  }

  @override
  Widget build(BuildContext context) {
    final scaler = MediaQuery.textScalerOf(context);
    final itemHeight = math.max(
      47.0,
      9.0 + (scaler.scale(14.5) + scaler.scale(12.5)) * 1.4,
    );
    final maxListHeight =
        SideRailMetrics.clamp(141, (widget.windowHeight - 560) * 0.67, 235) +
        10;
    final contentHeight = widget.items.isEmpty
        ? 0.0
        : widget.items.length * itemHeight + 7.0;
    final listHeight = math.min(maxListHeight, contentHeight);
    final overflows = contentHeight > listHeight + 0.5;
    final showBottomFade = overflows && !_atEnd;

    Widget list = SizedBox(
      height: listHeight,
      child: MediaQuery.removePadding(
        context: context,
        removeTop: true,
        removeBottom: true,
        child: RawScrollbar(
          controller: _scroll,
          thumbColor: AppColors.recentThumb,
          thickness: 4,
          radius: const Radius.circular(4),
          padding: EdgeInsets.zero,
          child: ScrollConfiguration(
            behavior: ScrollConfiguration.of(context)
                .copyWith(scrollbars: false),
            child: ListView.builder(
              controller: _scroll,
              physics: overflows
                  ? const ClampingScrollPhysics()
                  : const NeverScrollableScrollPhysics(),
              padding: const EdgeInsets.only(bottom: 7),
              itemExtent: itemHeight,
              itemCount: widget.items.length,
              findChildIndexCallback: (key) {
                if (key is! ValueKey<String>) return null;
                final index = widget.items.indexWhere(
                  (entry) => entry.id == key.value,
                );
                return index >= 0 ? index : null;
              },
              itemBuilder: (context, index) {
                final item = widget.items[index];
                return _SideRecentTile(
                  key: ValueKey<String>(item.id),
                  item: item,
                  height: itemHeight,
                  selected: item.id == widget.highlightedId,
                  onPick: () => widget.onPick(item.id),
                  onPin: item.item == null
                      ? null
                      : () => widget.onPin(item.item!),
                );
              },
            ),
          ),
        ),
      ),
    );

    if (showBottomFade && listHeight > 0) {
      final fadeStart = math.max(0.0, (listHeight - 26.0) / listHeight);
      list = ShaderMask(
        blendMode: BlendMode.dstIn,
        shaderCallback: (rect) => LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          stops: [0.0, fadeStart, 1.0],
          colors: const [Colors.black, Colors.black, Color(0x33000000)],
        ).createShader(rect),
        child: list,
      );
    }

    return ClipRect(
      child: AnimatedAlign(
        alignment: Alignment.topCenter,
        heightFactor: widget.open ? 1.0 : 0.0,
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 220),
        curve: Curves.ease,
        child: ExcludeFocus(
          excluding: !widget.open,
          child: ExcludeSemantics(
            excluding: !widget.open,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(14, 8, 11, 3),
                  child: Text(
                    widget.title,
                    style: sideRailTextStyle(
                      fontSize: 12.5,
                      height: 1.6,
                      color: AppColors.recentHeading,
                    ),
                  ),
                ),
                if (listHeight > 0) list,
                const ColoredBox(
                  color: AppColors.mypageRailLine,
                  child: SizedBox(height: 1, width: double.infinity),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _SideRecentTile extends StatefulWidget {
  const _SideRecentTile({
    super.key,
    required this.item,
    required this.height,
    required this.selected,
    required this.onPick,
    this.onPin,
  });

  final _RecentItem item;
  final double height;
  final bool selected;
  final VoidCallback onPick;
  final VoidCallback? onPin;

  @override
  State<_SideRecentTile> createState() => _SideRecentTileState();
}

class _SideRecentTileState extends State<_SideRecentTile> {
  bool _hovered = false;
  bool _pinHovered = false;
  bool _itemFocused = false;
  bool _pinFocused = false;
  bool _itemFocusHighlight = false;
  bool _pinFocusHighlight = false;

  bool get _isTouchDevice =>
      (defaultTargetPlatform == TargetPlatform.android ||
          defaultTargetPlatform == TargetPlatform.iOS) &&
      !RendererBinding.instance.mouseTracker.mouseIsConnected;

  @override
  Widget build(BuildContext context) {
    final past = widget.item.item;
    final pinned = past?.isPinned ?? false;
    final showsPin =
        past != null &&
        (widget.selected ||
            pinned ||
            _hovered ||
            _itemFocused ||
            _pinFocused ||
            _isTouchDevice);
    final fill = widget.selected
        ? AppColors.recentSelectedFill
        : (_hovered ? AppColors.recentHoverFill : Colors.transparent);

    Widget? pinButton;
    if (past != null) {
      final tooltip = pinned ? '고정 풀기' : '고정하기';
      Widget pinBox = MouseRegion(
        cursor: showsPin ? SystemMouseCursors.click : MouseCursor.defer,
        onEnter: (_) => setState(() => _pinHovered = true),
        onExit: (_) => setState(() => _pinHovered = false),
        child: GestureDetector(
          behavior: showsPin
              ? HitTestBehavior.opaque
              : HitTestBehavior.deferToChild,
          onTap: showsPin ? widget.onPin : null,
          child: DecoratedBox(
            position: DecorationPosition.foreground,
            decoration: _pinFocusHighlight
                ? BoxDecoration(
                    borderRadius: BorderRadius.circular(6),
                    border: Border.all(color: AppColors.green, width: 2),
                  )
                : const BoxDecoration(),
            child: DecoratedBox(
              decoration: BoxDecoration(
                color: showsPin && _pinHovered
                    ? const Color(0x1A047857)
                    : Colors.transparent,
                borderRadius: BorderRadius.circular(6),
              ),
              child: SizedBox(
                width: 28,
                height: 24,
                child: showsPin
                    ? Center(
                        child: CustomPaint(
                          size: const Size(15, 15),
                          painter: _PinPainter(
                            pinned: pinned,
                            color: pinned
                                ? AppColors.green
                                : (_pinHovered
                                      ? AppColors.mypageMenuSelectedText
                                      : AppColors.recentPin),
                          ),
                        ),
                      )
                    : null,
              ),
            ),
          ),
        ),
      );
      if (showsPin) {
        pinBox = Tooltip(message: tooltip, child: pinBox);
      }
      pinButton = Positioned(
        right: 4,
        top: 2,
        child: Semantics(
          button: true,
          toggled: pinned,
          label: '${widget.item.title} $tooltip',
          excludeSemantics: true,
          onTap: widget.onPin,
          child: FocusTraversalOrder(
            order: const NumericFocusOrder(1),
            child: FocusableActionDetector(
              onFocusChange: (hasFocus) =>
                  setState(() => _pinFocused = hasFocus),
              onShowFocusHighlight: (value) =>
                  setState(() => _pinFocusHighlight = value),
              actions: <Type, Action<Intent>>{
                if (widget.onPin != null)
                  ActivateIntent: CallbackAction<ActivateIntent>(
                    onInvoke: (_) {
                      widget.onPin!();
                      return null;
                    },
                  ),
                // 웹에서는 Enter가 ButtonActivateIntent로 온다.
                if (widget.onPin != null)
                  ButtonActivateIntent: CallbackAction<ButtonActivateIntent>(
                    onInvoke: (_) {
                      widget.onPin!();
                      return null;
                    },
                  ),
              },
              child: pinBox,
            ),
          ),
        ),
      );
    }

    return FocusTraversalGroup(
      policy: OrderedTraversalPolicy(),
      child: MouseRegion(
        cursor: SystemMouseCursors.click,
        onEnter: (_) => setState(() => _hovered = true),
        onExit: (_) => setState(() => _hovered = false),
        child: SizedBox(
          height: widget.height,
          child: Stack(
            children: [
              Positioned.fill(
                child: Semantics(
                  button: true,
                  selected: widget.selected,
                  child: FocusTraversalOrder(
                    order: const NumericFocusOrder(0),
                    child: FocusableActionDetector(
                      onFocusChange: (hasFocus) =>
                          setState(() => _itemFocused = hasFocus),
                      onShowFocusHighlight: (value) =>
                          setState(() => _itemFocusHighlight = value),
                      actions: <Type, Action<Intent>>{
                        ActivateIntent: CallbackAction<ActivateIntent>(
                          onInvoke: (_) {
                            widget.onPick();
                            return null;
                          },
                        ),
                        ButtonActivateIntent:
                            CallbackAction<ButtonActivateIntent>(
                              onInvoke: (_) {
                                widget.onPick();
                                return null;
                              },
                            ),
                      },
                      child: GestureDetector(
                        behavior: HitTestBehavior.opaque,
                        onTap: widget.onPick,
                        child: DecoratedBox(
                          position: DecorationPosition.foreground,
                          decoration: _itemFocusHighlight
                              ? BoxDecoration(
                                  borderRadius: BorderRadius.circular(7),
                                  border: Border.all(
                                    color: AppColors.green,
                                    width: 2,
                                  ),
                                )
                              : const BoxDecoration(),
                          child: DecoratedBox(
                            decoration: BoxDecoration(
                              color: fill,
                              borderRadius: BorderRadius.circular(7),
                            ),
                            child: Padding(
                              padding: const EdgeInsets.fromLTRB(14, 4, 9, 4),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                mainAxisAlignment: MainAxisAlignment.center,
                                children: [
                                  Padding(
                                    padding: EdgeInsets.only(
                                      right: past != null ? 22 : 0,
                                    ),
                                    child: Text(
                                      widget.item.title,
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: sideRailTextStyle(
                                        fontSize: 14.5,
                                        height: 1.4,
                                        fontWeight: FontWeight.w700,
                                        color: AppColors.railTitle,
                                      ),
                                    ),
                                  ),
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          widget.item.note,
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: sideRailTextStyle(
                                            fontSize: 12.5,
                                            height: 1.4,
                                            color: AppColors.recentMeta,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(width: 8),
                                      Text(
                                        widget.item.when,
                                        style: sideRailTextStyle(
                                          fontSize: 12.5,
                                          height: 1.4,
                                          color: AppColors.recentMeta,
                                        ),
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              ?pinButton,
            ],
          ),
        ),
      ),
    );
  }
}

class _SmallChevronPainter extends CustomPainter {
  const _SmallChevronPainter(this.color);
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.7
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    final path = Path()
      ..moveTo(2.5, 4.5)
      ..lineTo(6.0, 8.0)
      ..lineTo(9.5, 4.5);
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(covariant _SmallChevronPainter oldDelegate) =>
      oldDelegate.color != color;
}

class _PinPainter extends CustomPainter {
  const _PinPainter({required this.pinned, required this.color});
  final bool pinned;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final s = size.width / 16.0;
    final head = Path()
      ..moveTo(5.6 * s, 1.9 * s)
      ..lineTo(10.4 * s, 1.9 * s)
      ..lineTo(9.7 * s, 5.9 * s)
      ..lineTo(12.2 * s, 8.3 * s)
      ..lineTo(12.2 * s, 9.5 * s)
      ..lineTo(3.8 * s, 9.5 * s)
      ..lineTo(3.8 * s, 8.3 * s)
      ..lineTo(6.3 * s, 5.9 * s)
      ..close();
    if (pinned) {
      canvas.drawPath(
        head,
        Paint()
          ..color = color
          ..style = PaintingStyle.fill,
      );
    }
    final stroke = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.35 * s
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    canvas
      ..drawPath(head, stroke)
      ..drawLine(Offset(8.0 * s, 9.6 * s), Offset(8.0 * s, 14.2 * s), stroke);
  }

  @override
  bool shouldRepaint(covariant _PinPainter oldDelegate) =>
      oldDelegate.pinned != pinned || oldDelegate.color != color;
}

class _RecentItem {
  const _RecentItem({
    required this.id,
    required this.title,
    required this.note,
    required this.when,
    this.item,
  });
  final String id;
  final String title;
  final String note;
  final String when;

  /// 예시 인물이면 null이고, 고정할 수 없다.
  final PastRecommendation? item;
}

class _TopRailTitle extends StatelessWidget {
  const _TopRailTitle();

  @override
  Widget build(BuildContext context) => Semantics(
    header: true,
    child: const KoText(
      '마이페이지',
      style: TextStyle(
        fontSize: 26,
        fontWeight: FontWeight.w800,
        color: AppColors.ink,
      ),
    ),
  );
}

/// 읽지 않은 알림 수(좁은 화면 메뉴와 위쪽 종 아이콘에서 쓴다).
class CountBadge extends StatelessWidget {
  const CountBadge(this.count, {super.key});
  final int count;

  @override
  Widget build(BuildContext context) => Semantics(
    label: '읽지 않은 알림 $count개',
    excludeSemantics: true,
    child: CircleAvatar(
      radius: 10,
      backgroundColor: AppColors.warning,
      child: Text(
        '$count',
        style: const TextStyle(
          fontSize: 12,
          height: 1,
          fontWeight: FontWeight.w800,
          color: Colors.white,
        ),
      ),
    ),
  );
}
