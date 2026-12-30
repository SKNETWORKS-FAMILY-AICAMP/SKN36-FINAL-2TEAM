import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/notice.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../ui_033_assistant/help_parts.dart';
import 'notice_controller.dart';
import 'notice_preview.dart';
import 'notice_settings_form.dart';
import 'page_heading.dart';

/// 마이페이지의 알림·일정. 직접 정한 날짜로만 알린다.
class AlertsPage extends StatefulWidget {
  const AlertsPage({super.key});

  @override
  State<AlertsPage> createState() => _AlertsPageState();
}

class _AlertsPageState extends State<AlertsPage> {
  final _keys = {for (final spot in NoticeSpot.values) spot: GlobalKey()};
  final _settings = ExpansibleController();
  NoticeController? _notices;
  NoticeKind? _kind;
  bool _onlyNew = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final notices = AppScope.of(context).notices;
    if (_notices == notices) return;
    _notices?.removeListener(_goToSpot);
    _notices = notices..addListener(_goToSpot);
    _goToSpot();
  }

  @override
  void dispose() {
    _notices?.removeListener(_goToSpot);
    _settings.dispose();
    super.dispose();
  }

  /// 종이나 목록에서 고른 자리로 옮긴다.
  void _goToSpot() {
    final spot = _notices!.spot;
    if (spot == null) return;
    _notices!.spot = null;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      final target = _keys[spot]!.currentContext;
      if (!mounted || target == null) return;
      if (spot == NoticeSpot.settings) _settings.expand();
      Scrollable.ensureVisible(
        target,
        // 넓은 화면의 상세는 옆에 있으니, 화면 위로 벗어났을 때만 옮긴다.
        alignmentPolicy: spot == NoticeSpot.detail && _isWide
            ? ScrollPositionAlignmentPolicy.keepVisibleAtStart
            : ScrollPositionAlignmentPolicy.explicit,
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 250),
      );
    });
  }

  bool get _isWide => MediaQuery.sizeOf(context).width >= Breakpoints.wide;

  Future<void> _turnOff(NoticeKind kind) async {
    await _notices!.turnOff(kind);
    if (mounted) showNotice(context, '${kind.label} 알림을 껐어요.');
  }

  void _askHelper(Notice notice) {
    AppScope.of(context).assistant.openFromNotice(notice);
    context.go(AppRoutes.assistant);
  }

  @override
  Widget build(BuildContext context) {
    final notices = _notices!;
    return ListenableBuilder(
      listenable: notices,
      builder: (context, _) {
        final all = notices.notices;
        final shown = [
          for (final notice in all)
            if ((_kind == null || notice.kind == _kind) &&
                (!_onlyNew || notice.isNew))
              notice,
        ];
        final list = Column(
          key: _keys[NoticeSpot.list],
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (shown.isEmpty)
              KoText(
                all.isEmpty
                    ? '지금 보여 드릴 알림이 없어요. 아래 알림 설정에서 날짜를 정해 주세요.'
                    : '고른 조건의 알림이 없어요. 다른 종류를 고르거나 ‘읽지 않은 것만’을 꺼 보세요.',
                style: helpText,
              )
            else
              const Divider(height: 1, color: AppColors.line),
            for (final notice in shown)
              NoticeTile(
                notice: notice,
                selected: notice.id == notices.selectedId,
                onTap: () => notices.open(notice),
              ),
          ],
        );
        final detail = _Detail(
          key: _keys[NoticeSpot.detail],
          notices: notices,
          notice: notices.selected,
          onBack: _isWide ? null : () => notices.goTo(NoticeSpot.list),
          onSettings: () => notices.goTo(NoticeSpot.settings),
          onTurnOff: _turnOff,
          onAskHelper: _askHelper,
        );
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            PageHeading(
              title: '알림·일정',
              note: '정한 일정과 관심 정책을 놓치지 않게 살펴봐요.',
              action: OutlinedButton.icon(
                onPressed: () => notices.goTo(NoticeSpot.settings),
                icon: const Icon(Icons.notifications_none, size: 19),
                label: const Text('일정·알림 설정'),
              ),
            ),
            if (notices.settings.isExample) ...[
              const HelpBox(
                children: [
                  KoText('미리 채운 날짜는 가상 일정이에요.', style: helpStrong),
                  KoText(
                    '이 화면에서만 보이고, 실제 푸시·문자·이메일은 보내지 않아요.',
                    style: helpText,
                  ),
                ],
              ),
              const SizedBox(height: 12),
            ],
            _Push(notices: notices),
            const SizedBox(height: 16),
            if (notices.error case final error?) ...[
              KoText(error, style: warningText),
              const SizedBox(height: 8),
              Align(
                alignment: Alignment.centerLeft,
                child: FilledButton(
                  onPressed: notices.load,
                  child: const Text('다시 시도하기'),
                ),
              ),
              const SizedBox(height: 16),
            ],
            _NoticeCounts(
              unread: notices.unread,
              total: all.length,
              done: all.where((notice) => notice.isDone).length,
            ),
            const SizedBox(height: 14),
            LayoutBuilder(
              builder: (context, box) {
                final kindSelect = SizedBox(
                  width: 176,
                  child: Semantics(
                    label: '알림 종류',
                    child: SelectField<NoticeKind?>(
                      value: _kind,
                      options: {
                        null: '모든 알림',
                        for (final kind in NoticeKind.values) kind: kind.label,
                      },
                      onChanged: (kind) => setState(() => _kind = kind),
                    ),
                  ),
                );
                final unreadChip = FilterChip(
                  label: const Text('읽지 않은 것만'),
                  selected: _onlyNew,
                  onSelected: (value) => setState(() => _onlyNew = value),
                );
                final markAllButton = OutlinedButton(
                  onPressed: notices.unread == 0
                      ? null
                      : () => notices.markAllRead(all),
                  child: const Text('모두 읽음으로 표시'),
                );
                if (box.maxWidth >= 560) {
                  return Row(
                    children: [
                      kindSelect,
                      const SizedBox(width: 10),
                      unreadChip,
                      const Spacer(),
                      markAllButton,
                    ],
                  );
                }
                return Wrap(
                  spacing: 10,
                  runSpacing: 8,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [kindSelect, unreadChip, markAllButton],
                );
              },
            ),
            const SizedBox(height: 14),
            if (_isWide)
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(flex: 5, child: list),
                  const SizedBox(width: 18),
                  Expanded(flex: 6, child: detail),
                ],
              )
            else ...[
              list,
              const SizedBox(height: 8),
              detail,
            ],
            const SizedBox(height: 18),
            _Saved(notices: notices),
            const SizedBox(height: 18),
            NoticeSettingsForm(
              key: _keys[NoticeSpot.settings],
              notices: notices,
              controller: _settings,
            ),
            const SizedBox(height: 14),
            const KoText(
              '실제 발송·결제·신청은 하지 않고, 새로고침하면 처음으로 돌아가요.',
              style: smallMuted,
            ),
          ],
        );
      },
    );
  }
}

class _Detail extends StatelessWidget {
  const _Detail({
    super.key,
    required this.notices,
    required this.notice,
    required this.onBack,
    required this.onSettings,
    required this.onTurnOff,
    required this.onAskHelper,
  });
  final NoticeController notices;
  final Notice? notice;

  /// 목록이 옆에 보이지 않을 때만 받는다.
  final VoidCallback? onBack;
  final VoidCallback onSettings;
  final ValueChanged<NoticeKind> onTurnOff;
  final ValueChanged<Notice> onAskHelper;

  @override
  Widget build(BuildContext context) {
    final notice = this.notice;
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: AppColors.card,
        border: Border.all(color: AppColors.rule),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: notice == null
            ? const [
                CardTitle('어떤 알림인지 자세히 살펴봐요'),
                SizedBox(height: 6),
                KoText('목록에서 알림을 고르면 여기에 보여 드려요.', style: helpText),
              ]
            : [
                if (onBack != null)
                  TextButton(
                    onPressed: onBack,
                    child: const Text('‹ 알림 목록으로 돌아가기'),
                  ),
                NoticeTags(notice),
                const SizedBox(height: 8),
                CardTitle(notice.title),
                Text(noticeStatusLine(notice), style: smallMuted),
                const SizedBox(height: 8),
                for (final (label, value) in notice.facts)
                  ValueRow(label, value),
                ValueRow('알림 시점', _leadText(notice)),
                const SizedBox(height: 8),
                for (final text in notice.body)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: KoText(text, style: helpText),
                  ),
                if (notice.kind == NoticeKind.moving)
                  _MovingList(notices: notices, notice: notice),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (notice.isDone)
                      OutlinedButton(
                        onPressed: () => notices.setDone(notice, done: false),
                        child: const Text('확인 완료 표시 취소'),
                      )
                    else
                      FilledButton(
                        onPressed: () => notices.setDone(notice, done: true),
                        child: Text(notice.doneLabel),
                      ),
                    if (notice.action case final action?)
                      OutlinedButton(
                        onPressed: () => onAskHelper(notice),
                        child: Text(action.label),
                      ),
                    TextButton(
                      onPressed: onSettings,
                      child: const Text('일정·알림 설정 고치기'),
                    ),
                    TextButton(
                      onPressed: () => onTurnOff(notice.kind),
                      child: const Text('이 종류 알림 끄기'),
                    ),
                  ],
                ),
              ],
      ),
    );
  }

  String _leadText(Notice notice) {
    final due = notice.due;
    final from = DateTime(due.year, due.month, due.day - notice.lead);
    return '${formatDate(from)}부터 · ${notice.lead == 0 ? '당일' : '${notice.lead}일 전'}';
  }
}

class _MovingList extends StatelessWidget {
  const _MovingList({required this.notices, required this.notice});
  final NoticeController notices;
  final Notice notice;

  @override
  Widget build(BuildContext context) {
    // 전날 알림에서는 아직 못 챙긴 앞의 준비도 함께 보여 준다.
    final groups = {
      for (final MapEntry(key: lead, value: tasks) in movingTasks.entries)
        if (lead >= notice.lead) lead: tasks,
    };
    final ids = groups.values.expand((tasks) => tasks.keys);
    final checked = ids.where(notices.movingChecks.contains).length;
    return HelpBox(
      children: [
        KoText('이사 준비 ${ids.length}개 중 $checked개 확인', style: helpStrong),
        const SizedBox(height: 8),
        LinearProgressIndicator(
          value: checked / ids.length,
          semanticsLabel: '이사 준비 확인 진행',
        ),
        for (final MapEntry(key: lead, value: tasks) in groups.entries) ...[
          HelpHeading(lead == 7 ? '7일 전부터 준비할 일' : '전날·당일 확인할 일'),
          for (final MapEntry(key: id, value: text) in tasks.entries)
            CheckLine(
              label: text,
              value: notices.movingChecks.contains(id),
              onChanged: (checked) => notices.checkMoving(id, checked: checked),
            ),
        ],
        const KoText(
          '체크한 내용은 이 기기에만 저장돼요. 같은 이사일의 체크 기록은 이어져요. 아직 못 챙긴 것은 비워 두어도 괜찮아요.',
          style: smallMuted,
        ),
      ],
    );
  }
}

/// 저장한 일정을 한눈에 보여 준다.
class _Saved extends StatelessWidget {
  const _Saved({required this.notices});
  final NoticeController notices;

  @override
  Widget build(BuildContext context) {
    final settings = notices.settings;
    final today = DateUtils.dateOnly(DateTime.now());
    final end = settings.leaseEnd;
    final rent = notices.nextRentDay(today);
    final isOn = settings.enabled.contains;
    return HelpBox(
      children: [
        const KoText('저장한 일정', style: helpHeading),
        const SizedBox(height: 4),
        if (end != null)
          KoText(
            '${_leftText(_daysBetween(today, end))} · ${formatDate(end)}',
            style: helpStrong,
          ),
        KoText(
          '월세: ${!isOn(NoticeKind.rent) || rent == null ? '알림 꺼짐' : '매월 ${settings.rentDay}일 · 다음 납입일 ${formatDate(rent)}'}',
          style: helpText,
        ),
        KoText(
          '재계약 준비: ${!isOn(NoticeKind.renewal) || end == null ? '알림 꺼짐' : '${formatDate(DateTime(end.year, end.month, end.day - settings.renewalLead))}부터 알려 드려요'}',
          style: helpText,
        ),
        KoText(
          '정책: ${!isOn(NoticeKind.policy) ? '알림 꺼짐' : '고른 정책 ${settings.policyIds.length}개'}',
          style: helpText,
        ),
      ],
    );
  }

  static int _daysBetween(DateTime from, DateTime to) => DateTime.utc(
    to.year,
    to.month,
    to.day,
  ).difference(DateTime.utc(from.year, from.month, from.day)).inDays;

  static String _leftText(int days) => switch (days) {
    > 0 => '계약 종료까지 $days일 남았어요',
    0 => '오늘이 계약 종료일이에요',
    _ => '계약 종료일이 ${-days}일 지났어요',
  };
}

/// 켤 때만 휴대폰의 알림 권한을 묻는다. 거절해도 알림함은 그대로 쓴다(결정 19번).
class _Push extends StatelessWidget {
  const _Push({required this.notices});
  final NoticeController notices;

  Future<void> _ask(BuildContext context) async {
    final agreed = await showAppDialog<bool>(
      context,
      title: '휴대폰으로 알림을 받을까요?',
      children: const [
        KoText('월세 납입일과 계약 종료일처럼 직접 정한 일정만 알려 드려요.', style: dialogText),
        SizedBox(height: 8),
        KoText(
          '실제 앱에서는 이때 휴대폰의 알림 권한 창이 떠요. 지금은 두 버튼으로 결과만 볼 수 있어요.',
          style: smallMuted,
        ),
      ],
      actions: (dialog) => [
        OutlinedButton(
          onPressed: () => Navigator.pop(dialog, false),
          child: const Text('허용 안 함'),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(dialog, true),
          child: const Text('허용'),
        ),
      ],
    );
    if (agreed == null || !context.mounted) return;
    notices.setPush(agreed ? PushState.on : PushState.blocked);
    showNotice(
      context,
      agreed
          ? '앱 알림을 켰어요. 체험이라 실제로 보내지는 않아요.'
          : '앱 알림을 켜지 않았어요. 알림은 이 목록에서 볼 수 있어요.',
    );
  }

  @override
  Widget build(BuildContext context) {
    final (title, note, button) = switch (notices.push) {
      PushState.off => ('앱 알림 꺼짐', '켜면 앱을 닫아 두어도 휴대폰으로 알려 드려요.', '앱 알림 켜기'),
      PushState.on => ('앱 알림 켜짐', '여기 모이는 알림을 휴대폰으로도 알려 드려요.', '앱 알림 끄기'),
      PushState.blocked => (
        '휴대폰에서 알림을 막아 두었어요',
        '알림은 이 목록에서 계속 볼 수 있어요. 받으려면 휴대폰 설정에서 알림을 허용해 주세요.',
        '다시 켜기',
      ),
    };
    final action = OutlinedButton(
      onPressed: () {
        if (notices.push != PushState.on) {
          _ask(context);
          return;
        }
        notices.setPush(PushState.off);
        showNotice(context, '앱 알림을 껐어요.');
      },
      style: OutlinedButton.styleFrom(backgroundColor: AppColors.paper),
      child: Text(button),
    );
    return HelpBox(
      children: [
        LayoutBuilder(
          builder: (context, box) {
            final copy = Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                KoText(title, style: helpStrong),
                KoText(note, style: helpText),
              ],
            );
            if (box.maxWidth >= 520) {
              return Row(
                children: [
                  Expanded(child: copy),
                  const SizedBox(width: 14),
                  action,
                ],
              );
            }
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                copy,
                const SizedBox(height: 10),
                Align(alignment: Alignment.centerRight, child: action),
              ],
            );
          },
        ),
      ],
    );
  }
}

class _NoticeCounts extends StatelessWidget {
  const _NoticeCounts({
    required this.unread,
    required this.total,
    required this.done,
  });
  final int unread;
  final int total;
  final int done;

  @override
  Widget build(BuildContext context) {
    final items = [
      ('읽지 않은 알림', unread, true),
      ('표시 중', total, false),
      ('확인 완료', done, false),
    ];
    return DecoratedBox(
      decoration: const BoxDecoration(
        border: Border.symmetric(horizontal: BorderSide(color: AppColors.line)),
      ),
      child: IntrinsicHeight(
        child: Row(
          children: [
            for (final (index, (label, count, strong)) in items.indexed) ...[
              if (index > 0)
                const VerticalDivider(
                  width: 1,
                  thickness: 1,
                  color: AppColors.line,
                ),
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 12,
                  ),
                  child: MergeSemantics(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(label, style: smallMuted),
                        const SizedBox(height: 2),
                        Text(
                          '$count',
                          style: TextStyle(
                            fontSize: 26,
                            height: 1.15,
                            fontWeight: FontWeight.w800,
                            color: strong ? AppColors.deepGreen : AppColors.ink,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
