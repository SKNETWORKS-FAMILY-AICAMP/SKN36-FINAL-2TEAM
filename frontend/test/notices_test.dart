import 'package:escapehome/app/app_scope.dart';
import 'package:escapehome/data/fake/fake_auth_repository.dart';
import 'package:escapehome/data/fake/fake_notice_repository.dart';
import 'package:escapehome/data/models/notice.dart';
import 'package:escapehome/screens/ui_004_mypage/notice_controller.dart';
import 'package:escapehome/screens/ui_004_mypage/notice_preview.dart';
import 'package:escapehome/screens/ui_033_assistant/assistant_controller.dart';
import 'package:escapehome/widgets/formatters.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

AppScope scopeOf(WidgetTester tester) =>
    tester.widget<AppScope>(find.byType(AppScope));

/// 전에 써 본 회원으로 들어간다. 예시 일정이 채워져 있다.
Future<NoticeController> openMypage(
  WidgetTester tester,
  String tab, {
  Size size = webSize,
  bool? isStill,
}) async {
  await pumpApp(
    tester,
    size: size,
    location: '/mypage?tab=$tab',
    isStill: isStill,
  );
  await tapVisible(tester, find.text('로그인하고 보기'));
  await signIn(tester, asNewcomer: false);
  return scopeOf(tester).notices;
}

void main() {
  test('그날이 없는 달에는 마지막 날에 낸다', () {
    expect(monthlyDue(DateTime(2027, 1, 30), 1, 31), DateTime(2027, 2, 28));
    expect(monthlyDue(DateTime(2027, 12, 5), 1, 10), DateTime(2028, 1, 10));
  });

  for (final (today, rentDay, due, next) in [
    (DateTime(2027, 1, 10), 11, DateTime(2027, 1, 11), DateTime(2027, 2, 11)),
    // 월말에는 다음 납입일이 다음 달에 있다.
    (DateTime(2026, 12, 31), 1, DateTime(2027, 1, 1), DateTime(2027, 2, 1)),
    (DateTime(2027, 1, 31), 1, DateTime(2027, 2, 1), DateTime(2027, 3, 1)),
    // 31일이 없는 달에는 마지막 날에 낸다.
    (DateTime(2027, 2, 27), 31, DateTime(2027, 2, 28), DateTime(2027, 3, 31)),
  ]) {
    test('${formatDate(today)}에 납입을 확인하면 다음 납입일이 한 달 뒤로 넘어간다', () async {
      final notices = NoticeController(
        FakeNoticeRepository(FakeAuthRepository(), now: () => today),
      );
      addTearDown(notices.dispose);
      await notices.saveSettings(
        NoticeSettings(
          enabled: const {NoticeKind.rent},
          rentDay: rentDay,
          rentWon: 600000,
        ),
      );
      expect(notices.nextRentDay(today), due);

      final notice = notices.notices.singleWhere((item) => item.due == due);
      await notices.setDone(notice, done: true);
      expect(notices.nextRentDay(today), next);

      await notices.setDone(notice, done: false);
      expect(notices.nextRentDay(today), due);
    });
  }

  test('켠 종류의 날짜가 없으면 저장할 수 없다', () {
    expect(const NoticeSettings().problem, isNull);
    expect(
      const NoticeSettings(enabled: {NoticeKind.rent}).problem,
      contains('납입일'),
    );
    expect(
      const NoticeSettings(enabled: {NoticeKind.renewal}).problem,
      contains('계약 종료일'),
    );
    expect(
      const NoticeSettings(enabled: {NoticeKind.policy}).problem,
      contains('정책'),
    );
  });

  testWidgets('비회원에게는 종이 보이지 않는다', (tester) async {
    await pumpApp(tester);
    expect(find.byType(NoticeBell).hitTestable(), findsNothing);
  });

  testWidgets('종에서 알림을 열면 읽은 것이 되고 자세한 내용을 본다', (tester) async {
    final notices = await openMypage(tester, 'analysis');
    final before = notices.unread;
    expect(before, greaterThan(0));
    await tapVisible(tester, find.byType(NoticeBell));
    await tapVisible(tester, findKo('내일은 월세 납입일이에요'));
    expect(notices.unread, before - 1);
    expect(notices.selected!.kind, NoticeKind.rent);
    await tapVisible(tester, find.text('납입 확인했어요'));
    expect(notices.selected!.isDone, isTrue);
    expect(find.text('확인 완료 표시 취소'), findsOneWidget);
    final today = DateTime.now();
    expect(notices.nextRentDay(today)!.isAfter(notices.selected!.due), isTrue);
  });

  testWidgets('읽지 않은 것만 보고 모두 읽을 수 있다', (tester) async {
    final notices = await openMypage(tester, 'alerts');
    await tapVisible(tester, find.text('읽지 않은 것만'));
    await tapVisible(tester, find.text('모두 읽음으로 표시'));
    expect(notices.unread, 0);
    expect(findKo('고른 조건의 알림이 없어요'), findsOneWidget);
  });

  testWidgets('재계약 알림에서 도우미의 법률 질문으로 이어진다', (tester) async {
    final notices = await openMypage(tester, 'alerts');
    final renewal = notices.notices.firstWhere(
      (notice) => notice.kind == NoticeKind.renewal,
    );
    await tapVisible(tester, findKo(renewal.title).first);
    await tapVisible(tester, find.text('도우미에게 준비할 내용 묻기'));
    final assistant = scopeOf(tester).assistant;
    expect(assistant.task, HelpTask.legal);
    expect(assistant.legalDraft, contains('재계약'));
  });

  testWidgets('이사 준비를 켜고 체크한 기록을 남긴다', (tester) async {
    final notices = await openMypage(tester, 'alerts');
    await tapVisible(tester, find.text('일정·알림 설정'));
    await tapVisible(tester, findKo('이사일에 맞춰 준비 알림 받기'));
    expect(notices.settings.enabled, isNot(contains(NoticeKind.moving)));
    await tapVisible(tester, find.text('알림 설정 저장하기'));
    expect(notices.settings.enabled, contains(NoticeKind.moving));
    expect(notices.settings.isExample, isFalse);
    final moving = notices.notices.firstWhere(
      (notice) => notice.kind == NoticeKind.moving,
    );
    await tapVisible(tester, findKo(moving.title).first);
    await tapVisible(tester, findKo('이사 방법과 예약 일정을 확인해요'));
    expect(notices.movingChecks, {'booking'});
    expect(findKo('이사 준비 4개 중 1개 확인'), findsOneWidget);
    expect(findKo('이 기기에만 저장돼요'), findsOneWidget);
    await tapVisible(tester, find.text('이 종류 알림 끄기'));
    expect(notices.settings.enabled, isNot(contains(NoticeKind.moving)));
  });

  testWidgets('앱 알림을 허용하지 않아도 목록은 그대로 본다', (tester) async {
    final notices = await openMypage(tester, 'alerts');
    final count = notices.notices.length;
    await tapVisible(tester, find.text('앱 알림 켜기'));
    await tapVisible(tester, find.text('허용 안 함'));
    expect(notices.push, PushState.blocked);
    expect(notices.notices, hasLength(count));
    expect(find.text('다시 켜기'), findsOneWidget);
  });

  testWidgets('관심 정책을 빼고 되돌리고 조건을 확인하러 간다', (tester) async {
    await openMypage(tester, 'profile');
    final policy = scopeOf(tester).assistant.policy;
    await settle(tester, policy.setSaved('FHI_SEO_001', true));
    await tapVisible(tester, find.text('빼기'));
    expect(policy.saved, isEmpty);
    await tapVisible(tester, find.text('되돌리기'));
    expect(policy.saved, {'FHI_SEO_001'});
    await tapVisible(tester, find.text('조건 확인하기'));
    expect(policy.selected!.id, 'FHI_SEO_001');
    expect(findKo('신청할 때 확인하는 내용이에요'), findsOneWidget);
  });

  testWidgets('정책 추가 정보를 고치고 지운다', (tester) async {
    await openMypage(tester, 'profile');
    final policy = scopeOf(tester).assistant.policy;
    await settle(tester, policy.saveInfo({'marital': 'SINGLE'}));
    expect(findKo('미혼'), findsOneWidget);
    await tapVisible(tester, find.text('고치기'));
    await tapVisible(tester, find.text('미혼'));
    await tapVisible(tester, find.text('기혼').last);
    expect(findKo('두 사람의 세전 연소득'), findsOneWidget);
    await tapVisible(tester, find.text('고친 내용 저장'));
    expect(policy.info!.answers, {'marital': 'MARRIED'});
    expect(findKo('확인한 날짜 ${formatDate(DateTime.now())}'), findsOneWidget);
    await tapVisible(tester, find.text('모두 지우기'));
    await tapVisible(tester, find.text('추가 정보 지우기'));
    expect(policy.info, isNull);
  });

  testWidgets('로그아웃하면 도우미와 알림에 남은 것을 지운다', (tester) async {
    // 로그아웃하면 움직이는 랜딩으로 가므로 멈춰 둔다.
    final notices = await openMypage(tester, 'profile', isStill: true);
    final assistant = scopeOf(tester).assistant;
    await settle(tester, assistant.policy.setSaved('FHI_SEO_001', true));
    expect(assistant.visit.sheets, isNotEmpty);
    await tapVisible(tester, find.text('로그아웃'));
    await tapVisible(tester, find.text('로그아웃').last);
    expect(notices.notices, isEmpty);
    expect(assistant.policy.saved, isEmpty);
    expect(assistant.visit.sheets, isEmpty);
    expect(find.byType(NoticeBell).hitTestable(), findsNothing);
  });

  testWidgets('탈퇴는 지워지는 내용을 확인한 뒤에만 한다', (tester) async {
    await openMypage(tester, 'profile', isStill: true);
    await tapVisible(tester, find.text('회원 탈퇴'));
    final leave = find.widgetWithText(OutlinedButton, '회원 탈퇴하기');
    expect(tester.widget<OutlinedButton>(leave).onPressed, isNull);
    await tapVisible(tester, findKo('지워지는 내용을 확인했어요'));
    await tapVisible(tester, leave);
    expect(scopeOf(tester).auth.isMember, isFalse);
  });

  for (final width in [360.0, 390.0, 800.0, 1000.0, 1200.0, 1440.0]) {
    testWidgets('너비 $width에서 알림과 내 정보가 넘치지 않는다', (tester) async {
      final notices = await openMypage(
        tester,
        'alerts',
        size: Size(width, 844),
      );
      await settle(
        tester,
        notices.saveSettings(
          notices.settings.copyWith(enabled: NoticeKind.values.toSet()),
        ),
      );
      for (final notice in notices.notices.toList()) {
        await settle(tester, notices.open(notice));
        expect(tester.takeException(), isNull, reason: notice.title);
      }
      await tapVisible(tester, find.text('일정·알림 설정'));
      expect(findKo('이사 예정일'), findsWidgets);
      expect(tester.takeException(), isNull);
      final policy = scopeOf(tester).assistant.policy;
      await settle(tester, policy.setSaved('FHI_NAT_008', true));
      await settle(tester, policy.saveInfo({'income': 'LE_3600'}));
      await tapVisible(tester, find.text('내 정보').first);
      expect(findKo('정책 추가 정보'), findsWidgets);
      expect(tester.takeException(), isNull);
      await tapVisible(tester, find.byType(NoticeBell));
      expect(find.text('알림 모두 보기'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }
}
