import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/answers.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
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
  });

  final MypageTab tab;
  final RecommendChatController chat;
  final List<ExampleRecommendation> examples;
  final String? selectedId;
  final int unread;
  final ValueChanged<String> onPick;
  final bool isSide;

  @override
  Widget build(BuildContext context) => isSide ? _side(context) : _top(context);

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

  Widget _side(BuildContext context) => Container(
    width: 228,
    decoration: const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: AppColors.chatBackground,
      ),
      border: Border(right: BorderSide(color: AppColors.rule)),
    ),
    child: ListView(
      padding: const EdgeInsets.fromLTRB(24, 26, 18, 20),
      children: [
        const _RailTitle(),
        const SizedBox(height: 26),
        _menu(context, MypageTab.analysis),
        if (tab == MypageTab.analysis) ...[
          const SizedBox(height: 8),
          Text(_listTitle, style: smallMuted),
          const SizedBox(height: 4),
          for (final item in _items) _recent(context, item),
        ],
        const Divider(),
        _menu(context, MypageTab.alerts),
        const Divider(),
        _menu(context, MypageTab.profile),
        const Divider(),
        const SizedBox(height: 16),
        Image.asset(
          tab == MypageTab.analysis
              ? 'assets/images/danji_map.webp'
              : 'assets/images/hanji_checklist.webp',
          height: 170,
          excludeFromSemantics: true,
        ),
        const SizedBox(height: 14),
        const Divider(),
        TextButton(
          onPressed: () => context.go(
            tab == MypageTab.analysis
                ? AppRoutes.recommend
                : AppRoutes.assistant,
          ),
          child: Row(
            children: [
              Expanded(
                child: Text(tab == MypageTab.analysis ? '추천 챗봇' : '도우미 챗봇'),
              ),
              const Icon(Icons.chevron_right, size: 20),
            ],
          ),
        ),
      ],
    ),
  );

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
              const Expanded(child: _RailTitle()),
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
                Expanded(child: _menu(context, each)),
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
                    SizedBox(width: 206, child: _recent(context, item)),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _menu(BuildContext context, MypageTab each) {
    final isOn = each == tab;
    return Semantics(
      button: true,
      selected: isOn,
      child: Material(
        color: isOn ? AppColors.soft : Colors.transparent,
        shape: !isOn
            ? null
            : isSide
            ? const Border(left: BorderSide(color: AppColors.green, width: 3))
            : const Border(
                bottom: BorderSide(color: AppColors.green, width: 3),
              ),
        child: InkWell(
          onTap: () => context.go(each.path),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 13),
            child: Row(
              mainAxisAlignment: isSide
                  ? MainAxisAlignment.start
                  : MainAxisAlignment.center,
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

  Widget _recent(BuildContext context, _RecentItem item) {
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

class _RailTitle extends StatelessWidget {
  const _RailTitle();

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

/// 읽지 않은 알림 수.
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
