import 'package:escapehome/app/landing_look.dart';
import 'package:escapehome/app/theme.dart';
import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/screens/ui_041_chat/region_card.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

/// 넘치는 배치가 있으면 Flutter가 오류를 내므로, 여러 폭에서 그려 보기만 해도 검사가 된다.
void main() {
  for (final width in [320.0, 390.0, 768.0, 1024.0, 1200.0, 1440.0, 1744.0]) {
    testWidgets('폭 ${width.round()}: 화면 4개와 결과가 넘치지 않는다', (tester) async {
      final size = Size(width, 844);
      final repositories = fakeRepositories();
      for (final path in [
        '/',
        '/chat/assistant',
        '/mypage',
        '/no-such-page',
        '/chat/recommend',
      ]) {
        await tester.pumpWidget(const SizedBox());
        await pumpApp(
          tester,
          size: size,
          location: path,
          repositories: repositories,
        );
        expect(tester.takeException(), isNull, reason: path);
      }
      final chat = chatOf(tester)..openManual();
      await tester.pumpAndSettle();
      // 질문마다 답변 버튼과 직접 입력 카드를 모두 그려 본다.
      for (final answer in talk) {
        chat.openManual();
        await tester.pumpAndSettle();
        chat.closeManual();
        await settle(tester, chat.send(answer));
      }
      chat
        ..setCondition(ConditionKey.facilities, facilityOptions)
        ..setCondition(ConditionKey.area, ['광진구', '관악구', '동작구', '강남구'])
        ..showFinance();
      await tester.pumpAndSettle();
      await settle(tester, chat.submitReview());
      await settle(tester, chat.confirmLifeTypeAndRecommend());

      // 비회원 결과 다음에는 회원 결과와 고치는 화면도 그린다.
      await repositories.auth.completeSignUp();
      await settle(tester, chat.onSignedIn(keepsConditions: true));
      expect(find.byType(RegionCard), findsWidgets);
      chat.startEditing();
      await tester.pumpAndSettle();
      chat.cancelEditing();
      await tester.pumpAndSettle();
      if (width < Breakpoints.mobile) {
        await tester.tap(find.text('내 조건 보기'));
        await tester.pumpAndSettle();
        expect(find.byType(BottomSheet), findsOneWidget);
      }
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('랜딩은 낮은 화면과 넓은 화면에서도 넘치지 않는다', (tester) async {
    for (final size in const [
      Size(390, 700),
      Size(1280, 600),
      Size(1920, 1080),
    ]) {
      await tester.pumpWidget(const SizedBox());
      await pumpApp(tester, size: size);
      expect(tester.takeException(), isNull, reason: '$size');
    }
  });

  test('저녁 6시 무렵부터 아침 6시 반 무렵까지 밤 그림을 쓴다', () {
    LandingLook at(int hour, int minute) =>
        LandingLook.at(DateTime(2026, 12, 26, hour, minute));
    expect(at(6, 35), LandingLook.night);
    expect(at(6, 36), LandingLook.day);
    expect(at(18, 5), LandingLook.day);
    expect(at(18, 6), LandingLook.night);
  });

  testWidgets('없는 주소는 안내 화면을 보여 준다', (tester) async {
    await pumpApp(tester, location: '/no-such-page', isStill: true);
    expect(findKo('찾는 화면이 없어요'), findsOneWidget);
    await tapVisible(tester, find.text('홈으로 가기'));
    expect(find.text('나에게 맞는 동네 찾기'), findsOneWidget);
  });
}
