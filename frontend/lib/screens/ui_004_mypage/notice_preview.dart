import 'dart:math' as math;

import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/notice.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import 'mypage_rail.dart';
import 'notice_controller.dart';

String noticeDueText(Notice notice) => notice.isDone
    ? '확인 완료'
    : switch (notice.daysLeft) {
        < 0 => '일정 지남',
        0 => '오늘',
        1 => '내일',
        final days => '$days일 남음',
      };

String noticeReadText(Notice notice) => notice.isDone
    ? '확인 완료'
    : notice.isRead
    ? '읽음'
    : '읽지 않음';

/// 머리말의 종. 회원에게만 보인다.
class NoticeBell extends StatelessWidget {
  const NoticeBell({super.key});

  @override
  Widget build(BuildContext context) {
    final scope = AppScope.of(context);
    return ListenableBuilder(
      listenable: Listenable.merge([scope.auth, scope.notices]),
      builder: (context, _) {
        if (!scope.auth.isMember) return const SizedBox.shrink();
        final unread = scope.notices.unread;
        return Builder(
          builder: (bellContext) => IconButton(
            onPressed: () => _showPreview(bellContext, scope.notices),
            tooltip: unread == 0
                ? '알림 보기, 새 알림 없음'
                : '알림 보기, 읽지 않은 알림 $unread개',
            icon: Stack(
              clipBehavior: Clip.none,
              children: [
                const Icon(Icons.notifications_none, color: AppColors.ink),
                if (unread > 0)
                  Positioned(
                    right: -9,
                    top: -8,
                    child: ExcludeSemantics(child: CountBadge(unread)),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }
}

Future<void> _showPreview(BuildContext bellContext, NoticeController notices) {
  final box = bellContext.findRenderObject() as RenderBox?;
  final bellRect = box != null && box.hasSize
      ? box.localToGlobal(Offset.zero) & box.size
      : const Rect.fromLTWH(0, 60, 40, 40);

  void open(BuildContext dialog, VoidCallback select) {
    Navigator.pop(dialog);
    select();
    if (bellContext.mounted) bellContext.go(AppRoutes.mypageAlerts);
  }

  return showGeneralDialog<void>(
    context: bellContext,
    barrierDismissible: true,
    barrierLabel: '알림 창 닫기',
    barrierColor: const Color(0x14183B28),
    transitionDuration: const Duration(milliseconds: 140),
    pageBuilder: (dialog, _, _) {
      final size = MediaQuery.sizeOf(dialog);
      final width = math.min(392.0, math.max(280.0, size.width - 24));
      final top = math.min(bellRect.bottom + 8, size.height - 160);
      final right = (size.width - bellRect.right)
          .clamp(12.0, math.max(12.0, size.width - width - 12))
          .toDouble();
      final maxHeight = math.max(180.0, size.height - top - 16);
      return SafeArea(
        child: Stack(
          children: [
            Positioned(
              top: top,
              right: right,
              width: width,
              child: ConstrainedBox(
                constraints: BoxConstraints(maxHeight: maxHeight),
                child: Material(
                  color: AppColors.paper,
                  elevation: 10,
                  shadowColor: AppColors.calloutShadow,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                    side: const BorderSide(color: AppColors.rule),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(18, 14, 14, 14),
                    child: ListenableBuilder(
                      listenable: notices,
                      builder: (dialog, _) => Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: Semantics(
                                  header: true,
                                  child: const Text(
                                    '알림',
                                    style: TextStyle(
                                      fontSize: 18,
                                      fontWeight: FontWeight.w800,
                                      color: AppColors.ink,
                                    ),
                                  ),
                                ),
                              ),
                              DialogCloseButton(
                                onPressed: () => Navigator.pop(dialog),
                              ),
                            ],
                          ),
                          KoText(
                            notices.unread == 0
                                ? '새 알림이 없어요. 실제로 보내지는 않는 체험이에요.'
                                : '새 알림 ${notices.unread}개 · 실제로 보내지는 않는 체험이에요.',
                            style: smallMuted,
                          ),
                          const SizedBox(height: 10),
                          if (notices.notices.isEmpty)
                            const KoText(
                              '지금 보여 드릴 알림이 없어요. 알림 설정에서 날짜를 정해 주세요.',
                            )
                          else
                            const Divider(height: 1, color: AppColors.line),
                          for (final notice in notices.notices.take(4))
                            NoticeTile(
                              notice: notice,
                              onTap: () =>
                                  open(dialog, () => notices.open(notice)),
                            ),
                          const SizedBox(height: 12),
                          FilledButton(
                            onPressed: () => open(
                              dialog,
                              () => notices.goTo(NoticeSpot.list),
                            ),
                            child: const Text('알림 모두 보기'),
                          ),
                          const SizedBox(height: 6),
                          Wrap(
                            alignment: WrapAlignment.spaceBetween,
                            spacing: 8,
                            runSpacing: 6,
                            children: [
                              OutlinedButton(
                                onPressed: notices.unread == 0
                                    ? null
                                    : () =>
                                          notices.markAllRead(notices.notices),
                                child: const Text('모두 읽음으로 표시'),
                              ),
                              OutlinedButton(
                                onPressed: () => open(
                                  dialog,
                                  () => notices.goTo(NoticeSpot.settings),
                                ),
                                child: const Text('알림 설정'),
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
          ],
        ),
      );
    },
  );
}

/// 알림 한 줄. 종 창과 알림 화면이 함께 쓴다.
class NoticeTile extends StatelessWidget {
  const NoticeTile({
    super.key,
    required this.notice,
    required this.onTap,
    this.selected = false,
  });
  final Notice notice;
  final VoidCallback onTap;
  final bool selected;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: Material(
      color: selected ? AppColors.selectedCard : AppColors.paper,
      shape: Border(
        bottom: const BorderSide(color: AppColors.line),
        left: selected
            ? const BorderSide(color: AppColors.green, width: 3)
            : BorderSide.none,
      ),
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 13),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  StatusTag(notice.kind.label, waiting: false),
                  const Spacer(),
                  StatusTag(
                    noticeDueText(notice),
                    waiting: !notice.isDone && notice.daysLeft <= 1,
                  ),
                ],
              ),
              const SizedBox(height: 7),
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (notice.isNew)
                    const Padding(
                      padding: EdgeInsets.only(top: 8, right: 7),
                      child: CircleAvatar(
                        radius: 4,
                        backgroundColor: AppColors.warning,
                      ),
                    ),
                  Expanded(
                    child: KoText(
                      notice.title,
                      style: const TextStyle(
                        fontSize: 15.5,
                        height: 1.5,
                        fontWeight: FontWeight.w800,
                        color: AppColors.ink,
                      ),
                    ),
                  ),
                ],
              ),
              KoText(notice.summary, style: const TextStyle(fontSize: 14)),
              const SizedBox(height: 3),
              Text(noticeStatusLine(notice), style: smallMuted),
            ],
          ),
        ),
      ),
    ),
  );
}

String noticeStatusLine(Notice notice) =>
    '${noticeReadText(notice)} · ${notice.isExample ? '예시로 채운 일정' : '직접 정한 일정'}';

class NoticeTags extends StatelessWidget {
  const NoticeTags(this.notice, {super.key});
  final Notice notice;

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 6,
    runSpacing: 6,
    children: [
      StatusTag(notice.kind.label, waiting: false),
      StatusTag(
        noticeDueText(notice),
        waiting: !notice.isDone && notice.daysLeft <= 1,
      ),
    ],
  );
}
