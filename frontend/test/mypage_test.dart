import 'package:escapehome/app/theme.dart';
import 'package:escapehome/data/models/answers.dart';
import 'package:escapehome/data/models/finance.dart';
import 'package:escapehome/screens/ui_004_mypage/analysis_target.dart';
import 'package:escapehome/screens/ui_004_mypage/compare_section.dart';
import 'package:escapehome/screens/ui_004_mypage/mypage_rail.dart';
import 'package:escapehome/screens/ui_004_mypage/region_analysis.dart';
import 'package:escapehome/screens/ui_004_mypage/report.dart';
import 'package:escapehome/widgets/seoul_map/seoul_map_view.dart';
import 'package:escapehome/widgets/side_rail.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

/// 전에 써 본 회원으로 마이페이지를 연다.
Future<void> openAsMember(
  WidgetTester tester, {
  Size size = webSize,
  String location = '/mypage',
}) async {
  await pumpApp(tester, size: size, location: location);
  await tapVisible(tester, find.text('로그인하고 보기'));
  await signIn(tester, asNewcomer: false);
}

SeoulMapView mapOf(WidgetTester tester) =>
    tester.widget<SeoulMapView>(find.byType(SeoulMapView));

void main() {
  testWidgets('비회원에게는 로그인 안내만 보이고, 처음 가입하면 예시 인물이 나온다', (tester) async {
    await pumpApp(tester, location: '/mypage');
    expect(findKo('마이페이지는 회원만 볼 수 있어요'), findsOneWidget);
    expect(find.byType(SeoulMapView), findsNothing);

    await tapVisible(tester, find.text('로그인하고 보기'));
    await signIn(tester);
    expect(findKo('아직 추천받은 동네가 없어서'), findsOneWidget);
    expect(findKo('지우의 첫 출근 준비'), findsOneWidget);
    // 30% 이상 분류에만 '중요하게 봄'이 붙고 '빼고 봄'은 나오지 않는다.
    expect(find.text('중요하게 봄'), findsOneWidget);
    expect(find.text('빼고 봄'), findsNothing);

    await tapVisible(tester, find.text('예시 · 수현'));
    expect(findKo('수현의 첫 자취 준비'), findsOneWidget);
  });

  testWidgets('지점과 길을 고르면 지도와 목록이 함께 바뀐다', (tester) async {
    await openAsMember(tester);
    expect(mapOf(tester).content.focus!.pointNo, 1);

    await tapVisible(tester, findKo('B 지점'));
    expect(mapOf(tester).content.focus!.pointNo, 2);
    expect(find.text('B 지점에서 가는 길'), findsOneWidget);

    await tapVisible(tester, find.text('다른 길 1'));
    expect(mapOf(tester).content.focus!.routeIndex, 1);

    // 동네를 바꾸면 첫 지점으로 돌아간다.
    final before = mapOf(tester).content.focus!.dong;
    await tapVisible(tester, findKo('2위').first);
    expect(mapOf(tester).content.focus!.dong, isNot(before));
    expect(mapOf(tester).content.focus!.pointNo, 1);
  });

  testWidgets('지도는 끌고 키워도 서울 밖으로 나가지 않는다', (tester) async {
    await openAsMember(tester);
    final map = find.byType(SeoulMapView);
    await tester.ensureVisible(map);
    await tester.pumpAndSettle();
    final camera = mapOf(tester).camera;
    final zoom = camera.zoom;

    await tester.tap(find.byIcon(Icons.remove));
    await tester.pumpAndSettle();
    expect(camera.zoom, lessThan(zoom));

    await tester.tap(find.text('전체'));
    await tester.pumpAndSettle();
    expect(camera.zoom, 1);
    for (var i = 0; i < 5; i++) {
      await tester.drag(map, const Offset(-400, 0));
    }
    await tester.pump(const Duration(milliseconds: 200));
    await tester.pumpAndSettle();
    expect(camera.center.dx, lessThanOrEqualTo(1006));
    expect(tester.takeException(), isNull);
  });

  testWidgets('카메라가 조금 움직이는 동안에는 지도를 새로 그리지 않고 멈춘 뒤 한 번만 다시 그린다', (
    tester,
  ) async {
    await openAsMember(tester);
    final map = find.byType(SeoulMapView);
    await tester.ensureVisible(map);
    await tester.pumpAndSettle();
    final paint = find.descendant(
      of: map,
      matching: find.byWidgetPredicate(
        (widget) =>
            widget is CustomPaint &&
            widget.painter.runtimeType.toString() == '_MapPainter',
      ),
    );
    CustomPainter currentPainter() =>
        tester.widget<CustomPaint>(paint).painter!;
    final camera = mapOf(tester).camera;
    final first = currentPainter();

    camera.pan(const Offset(24, 16));
    await tester.pump(const Duration(milliseconds: 50));
    expect(currentPainter().shouldRepaint(first), isFalse);

    camera.pan(const Offset(24, 16));
    await tester.pump(const Duration(milliseconds: 50));
    expect(currentPainter().shouldRepaint(first), isFalse);

    camera.zoomBy(1.25, const Offset(120, 120));
    await tester.pump(const Duration(milliseconds: 50));
    expect(currentPainter().shouldRepaint(first), isFalse);

    camera.zoomBy(0.75, const Offset(120, 120));
    await tester.pump(const Duration(milliseconds: 50));
    expect(currentPainter().shouldRepaint(first), isFalse);

    // 멈추면 새 그림을 한 장면에 한 조각씩 만든 뒤 바꾼다.
    await tester.pump(const Duration(milliseconds: 150));
    await tester.pumpAndSettle();
    final settled = currentPainter();
    expect(settled.shouldRepaint(first), isTrue);

    await tester.pump(const Duration(milliseconds: 200));
    expect(currentPainter().shouldRepaint(settled), isFalse);
  });

  testWidgets('휴대폰에서 지도를 위아래로 밀면 페이지가 넘어간다', (tester) async {
    await openAsMember(tester, size: const Size(390, 844));
    final map = find.byType(SeoulMapView);
    await tester.ensureVisible(map);
    await tester.pumpAndSettle();
    final camera = mapOf(tester).camera;
    final center = camera.center;
    final top = tester.getTopLeft(map).dy;

    await tester.drag(map, const Offset(0, -120));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(map).dy, lessThan(top - 60));
    expect(camera.center, center);

    final moved = tester.getTopLeft(map).dy;
    await tester.drag(map, const Offset(90, 10));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(map).dy, moved);
    expect(camera.center.dx, lessThan(center.dx));

    // 두 손가락은 위아래로 움직여도 지도를 키운다.
    final zoom = camera.zoom;
    final middle = tester.getCenter(map);
    final one = await tester.startGesture(middle, pointer: 21);
    final two = await tester.startGesture(
      middle + const Offset(0, 30),
      pointer: 22,
    );
    for (var i = 0; i < 6; i++) {
      await two.moveBy(const Offset(0, 10));
    }
    await one.up();
    await two.up();
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(map).dy, moved);
    expect(camera.zoom, greaterThan(zoom));
  });

  testWidgets('최근 추천을 고정하고, 비교 보고서를 연다', (tester) async {
    await openAsMember(tester);
    await tapVisible(tester, findKo('종합 분석 보고서').first);
    expect(findKo('이 추천이 지워지면 보고서도 함께 사라져요'), findsOneWidget);
    await tapVisible(tester, find.byTooltip('고정하기').first);
    expect(findKo('고정한 추천이라 새 추천을 받아도'), findsOneWidget);
    expect(chatOf(tester).recentsInOrder.first.isPinned, isTrue);
    expect(findKo('처음 필요한 돈'), findsOneWidget);
    await tapVisible(tester, find.text('보고서 보기 · 저장'));
    expect(find.text('PDF 저장 · 출력'), findsOneWidget);
    expect(findKo('한눈에 보기'), findsNothing);
    expect(find.text('한눈에 보기'), findsOneWidget);
    // 보고서를 보는 창에도 같은 안내가 있다.
    expect(findKo('고정한 추천이라 새 추천을 받아도'), findsNWidgets(2));
  });

  test('비교는 생활비와 초기 비용을 더하고, 같은 값이면 고르지 않는다', () async {
    final people = await fakeRepositories().records.examples();
    final item = people.first.item;
    item.answers.finance = FinanceInput.start.withValue(
      FinanceKey.expenses,
      800000,
    );
    final mine = AnalysisTarget.mine(item);
    final region = mine.regions.first;
    expect(monthlyCost(region, mine), region.detail!.rentWon! + 800000);
    expect(startCost(region, mine), region.detail!.depositWon! + 1000000);

    final same = CompareRow(
      title: '',
      basis: '',
      values: const [70.1, 70.2, null],
      format: (value) => '${value.round()}점',
      best: '',
    );
    expect(same.isBest(70.2), isFalse);

    final html = Report(mine).html;
    expect(html, contains(region.name));
    expect(html, isNot(contains('null')));
  });

  test('사용자가 적은 글자는 보고서 문서에서 태그가 되지 않는다', () async {
    final people = await fakeRepositories().records.examples();
    final item = people.first.item;
    final html = Report(
      AnalysisTarget.example(
        ExampleRecommendation(
          name: '<b>이름',
          title: '',
          description: '',
          item: item,
        ),
      ),
    ).html;
    expect(html, isNot(contains('<b>이름')));
  });

  for (final width in [320.0, 390.0, 768.0, 1024.0, 1440.0]) {
    testWidgets('폭 ${width.round()}: 지역 분석이 넘치지 않는다', (tester) async {
      await openAsMember(tester, size: Size(width, 844));
      expect(tester.takeException(), isNull);
      for (final title in [
        '종합 점수가 어떻게 나왔는지 보기',
        '전세 금액 분포 보기',
        '분류별 점수와 생활 종합은 어떻게 다른가요?',
      ]) {
        await tapVisible(tester, findKo(title));
      }
      await tapVisible(tester, find.text('출근지까지 보기'));
      expect(tester.takeException(), isNull);
      await tapVisible(tester, findKo('종합 분석 보고서').first);
      await tapVisible(tester, find.text('보고서 보기 · 저장'));
      expect(tester.takeException(), isNull);
    });
  }

  for (final width in [320.0, 360.0, 390.0, 820.0, 1000.0, 1100.0, 1440.0]) {
    testWidgets('폭 ${width.round()}: 시세 막대의 금액 글자가 붙거나 줄어들지 않는다', (
      tester,
    ) async {
      await openAsMember(tester, size: Size(width, 844));
      Finder label(String text) =>
          find.text(text.replaceFirst('~', '~\u200B'), skipOffstage: false);
      const labels = [
        ['500 미만', '500~999', '1,000~1,499', '1,500~1,999', '2,000 이상'],
        ['40 미만', '40~49', '50~59', '60~69', '70 이상'],
      ];
      for (final row in labels) {
        for (final (index, text) in row.indexed) {
          final rect = tester.getRect(label(text));
          // 화면에 그려진 크기가 원래 크기와 같으면 글자가 줄어들지 않은 것이다.
          expect(rect.width, closeTo(tester.getSize(label(text)).width, 0.1));
          expect(rect.height, lessThanOrEqualTo(34));
          if (index == 0) continue;
          final before = tester.getRect(label(row[index - 1]));
          expect(rect.left - before.right, greaterThan(7.9));
        }
      }
    });
  }

  for (final size in const [Size(1440, 900), Size(1366, 650)]) {
    testWidgets(
      '${size.width.round()}x${size.height.round()}: 세 왼쪽 메뉴가 넘치지 않고 챗봇 왼쪽 칸에는 굴릴 내용이 없다',
      (tester) async {
        final repositories = fakeRepositories();
        for (final path in [
          '/chat/recommend',
          '/chat/assistant?topic=policy',
        ]) {
          await tester.pumpWidget(const SizedBox());
          await pumpApp(
            tester,
            size: size,
            location: path,
            repositories: repositories,
          );
          expect(tester.takeException(), isNull, reason: path);
          final railScroll = find.descendant(
            of: find.byType(ChatSideRail),
            matching: find.byType(Scrollable),
          );
          expect(railScroll, findsOneWidget);
          expect(
            tester.state<ScrollableState>(railScroll).position.maxScrollExtent,
            0,
            reason: path,
          );
        }

        await tester.pumpWidget(const SizedBox());
        await openAsMember(tester, size: size);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets('마이페이지 왼쪽 메뉴는 접고 펴도 캐릭터·아래 버튼 자리가 같고 탭을 오가도 상태를 유지한다', (
    tester,
  ) async {
    await openAsMember(tester, size: const Size(1440, 900));
    final rail = find.byType(MypageRail);
    Finder inRail(String text) =>
        find.descendant(of: rail, matching: find.text(text));

    final mascotBefore = tester.getRect(find.byType(SideRailMascot));
    final bottomBefore = tester.getRect(find.byType(SideRailBottomButton));

    // 내 정보 탭에서도 최근 추천이 보이고, 누르면 지역 분석으로 간다.
    await tester.tap(inRail('내 정보'));
    await tester.pumpAndSettle();
    expect(findKo('내 정보'), findsWidgets);
    expect(inRail('남현동').hitTestable(), findsOneWidget);
    await tester.tap(inRail('남현동'));
    await tester.pumpAndSettle();
    expect(findKo('남현동 지역 분석'), findsOneWidget);

    // 지역 분석에서 지역 분석을 다시 누르면 접히고, 캐릭터·아래 버튼 자리는 그대로다.
    await tester.tap(inRail('지역 분석'));
    await tester.pumpAndSettle();
    expect(inRail('남현동').hitTestable(), findsNothing);
    expect(tester.getRect(find.byType(SideRailMascot)), mascotBefore);
    expect(tester.getRect(find.byType(SideRailBottomButton)), bottomBefore);

    // 다른 탭에 다녀와도 접힌 채로 있고, 다른 탭에서 지역 분석을 누르면 화면만 옮긴다.
    await tester.tap(inRail('내 정보'));
    await tester.pumpAndSettle();
    expect(inRail('남현동').hitTestable(), findsNothing);

    await tester.tap(inRail('지역 분석'));
    await tester.pumpAndSettle();
    expect(findKo('남현동 지역 분석'), findsOneWidget);
    expect(inRail('남현동').hitTestable(), findsNothing);

    // 다시 한 번 누르면 펼쳐지고 캐릭터·아래 버튼 자리는 여전히 같다.
    await tester.tap(inRail('지역 분석'));
    await tester.pumpAndSettle();
    expect(inRail('남현동').hitTestable(), findsOneWidget);
    expect(tester.getRect(find.byType(SideRailMascot)), mascotBefore);
    expect(tester.getRect(find.byType(SideRailBottomButton)), bottomBefore);
  });

  testWidgets('1440x900 마이페이지에서 Tab을 차례로 누르면 추천 6개를 지나 본문까지 가고 되돌아가지 않는다', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.windows;
    try {
      await openAsMember(tester, size: const Size(1440, 900));
      final rail = find.byType(MypageRail);
      Finder inRail(String text) =>
          find.descendant(of: rail, matching: find.text(text));

      final recents = chatOf(tester).recentsInOrder;
      expect(recents, hasLength(6));

      String currentStop() {
        final ctx = FocusManager.instance.primaryFocus?.context;
        if (ctx == null) return 'none';
        final focusFinder = find.byElementPredicate((e) => e == ctx);
        if (find
            .descendant(of: find.byType(RegionAnalysis), matching: focusFinder)
            .evaluate()
            .isNotEmpty) {
          return '본문';
        }
        for (final menu in ['지역 분석', '알림·일정', '내 정보', '추천 챗봇']) {
          if (find
              .descendant(of: focusFinder, matching: find.text(menu))
              .evaluate()
              .isNotEmpty) {
            return menu;
          }
        }
        for (final (index, entry) in recents.indexed) {
          final tile = find.descendant(
            of: rail,
            matching: find.byKey(ValueKey<String>(entry.id)),
          );
          if (find
              .descendant(of: tile, matching: focusFinder)
              .evaluate()
              .isEmpty) {
            continue;
          }
          if (find
              .descendant(of: focusFinder, matching: find.text(entry.title))
              .evaluate()
              .isNotEmpty) {
            return '추천 ${index + 1}';
          }
          return '핀 ${index + 1}';
        }
        return 'other';
      }

      Focus.of(tester.element(inRail('지역 분석'))).requestFocus();
      await tester.pumpAndSettle();

      final visitedNodes = <FocusNode>{FocusManager.instance.primaryFocus!};
      final stops = <String>[currentStop()];
      final expected = <String>[
        '지역 분석',
        for (var i = 1; i <= recents.length; i++) ...['추천 $i', '핀 $i'],
        '알림·일정',
        '내 정보',
        '추천 챗봇',
        '본문',
      ];

      for (var i = 0; i < expected.length - 1; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        final node = FocusManager.instance.primaryFocus!;
        expect(
          visitedNodes.add(node),
          isTrue,
          reason: '${i + 1}번째 Tab에서 이미 지나간 곳(${currentStop()})으로 되돌아감',
        );
        stops.add(currentStop());
      }
      expect(stops, expected);

      // Shift+Tab은 거꾸로 돌아간다.
      final reverseStops = <String>[];
      for (var i = 0; i < 5; i++) {
        await tester.sendKeyDownEvent(LogicalKeyboardKey.shiftLeft);
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.sendKeyUpEvent(LogicalKeyboardKey.shiftLeft);
        await tester.pumpAndSettle();
        reverseStops.add(currentStop());
      }
      expect(reverseStops, [
        '추천 챗봇',
        '내 정보',
        '알림·일정',
        '핀 ${recents.length}',
        '추천 ${recents.length}',
      ]);

      // 목록을 접으면 추천과 핀을 건너뛴다.
      await tester.tap(inRail('지역 분석'));
      await tester.pumpAndSettle();
      Focus.of(tester.element(inRail('지역 분석'))).requestFocus();
      await tester.pumpAndSettle();
      final collapsedStops = <String>[currentStop()];
      for (var i = 0; i < 4; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
        collapsedStops.add(currentStop());
      }
      expect(collapsedStops, ['지역 분석', '알림·일정', '내 정보', '추천 챗봇', '본문']);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('남현동 추천에 초점을 두고 Enter와 Space를 누르면 지역 분석이 열린다', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.windows;
    try {
      await openAsMember(tester, size: const Size(1440, 900));
      final rail = find.byType(MypageRail);
      Finder inRail(String text) =>
          find.descendant(of: rail, matching: find.text(text));
      Finder focusRings(double radius) => find.descendant(
        of: rail,
        matching: find.byWidgetPredicate((w) {
          if (w is! DecoratedBox ||
              w.position != DecorationPosition.foreground) {
            return false;
          }
          final d = w.decoration;
          return d is BoxDecoration &&
              d.borderRadius == BorderRadius.circular(radius) &&
              d.border == Border.all(color: AppColors.green, width: 2);
        }),
      );

      final recents = chatOf(tester).recentsInOrder;
      final firstTitle = recents.first.title;
      final namhyeonIndex = recents.indexWhere(
        (entry) => entry.title.contains('남현동'),
      );
      expect(namhyeonIndex, greaterThan(0));
      final tabsToNamhyeon = 1 + namhyeonIndex * 2;

      // 마우스로 눌렀을 때는 초록 테두리가 나오지 않는다.
      await tester.tap(inRail(firstTitle).first);
      await tester.pumpAndSettle();
      expect(focusRings(7), findsNothing);

      // 지역 분석에서 Tab으로 남현동까지 옮긴 뒤 Enter로 열린다.
      Focus.of(tester.element(inRail('지역 분석'))).requestFocus();
      await tester.pumpAndSettle();
      for (var i = 0; i < tabsToNamhyeon; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
      }

      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expect(findKo('남현동 지역 분석'), findsOneWidget);
      expect(focusRings(7), findsOneWidget);

      // 다른 추천으로 바꾼 뒤 다시 남현동에 초점을 두고 Space로도 열린다.
      await tester.tap(inRail(firstTitle).first);
      await tester.pumpAndSettle();
      expect(findKo('남현동 지역 분석'), findsNothing);
      Focus.of(tester.element(inRail('지역 분석'))).requestFocus();
      await tester.pumpAndSettle();
      for (var i = 0; i < tabsToNamhyeon; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
      }
      await tester.sendKeyEvent(LogicalKeyboardKey.space);
      await tester.pumpAndSettle();
      expect(findKo('남현동 지역 분석'), findsOneWidget);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  testWidgets('핀에 초점을 두고 Enter를 누르면 고정·해제되고 다른 추천으로 바뀌지 않는다', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.windows;
    try {
      await openAsMember(tester, size: const Size(1440, 900));
      final rail = find.byType(MypageRail);
      Finder inRail(String text) =>
          find.descendant(of: rail, matching: find.text(text));
      Finder pinRings() => find.descendant(
        of: rail,
        matching: find.byWidgetPredicate((w) {
          if (w is! DecoratedBox ||
              w.position != DecorationPosition.foreground) {
            return false;
          }
          final d = w.decoration;
          return d is BoxDecoration &&
              d.borderRadius == BorderRadius.circular(6) &&
              d.border == Border.all(color: AppColors.green, width: 2);
        }),
      );

      expect(findKo('신길7동 지역 분석'), findsOneWidget);
      final targetId = chatOf(tester).recentsInOrder[2].id;
      bool isTargetPinned() =>
          chatOf(tester).recentsInOrder
              .firstWhere((item) => item.id == targetId)
              .isPinned;
      expect(isTargetPinned(), isFalse);

      // 지역 분석 → 추천1 → 핀1 → 추천2 → 핀2 → 추천3(묵2동) → 핀3(묵2동 핀)
      Focus.of(tester.element(inRail('지역 분석'))).requestFocus();
      await tester.pumpAndSettle();
      for (var i = 0; i < 6; i++) {
        await tester.sendKeyEvent(LogicalKeyboardKey.tab);
        await tester.pumpAndSettle();
      }

      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expect(isTargetPinned(), isTrue);
      expect(pinRings(), findsOneWidget);
      expect(findKo('신길7동 지역 분석'), findsOneWidget);
      expect(findKo('묵2동 지역 분석'), findsNothing);

      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expect(isTargetPinned(), isFalse);
      expect(findKo('신길7동 지역 분석'), findsOneWidget);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  for (final size in const [Size(1440, 900), Size(1366, 650)]) {
    testWidgets(
      '${size.width.round()}x${size.height.round()}에서 글자 크기 1.25배로 마이페이지를 열어도 넘침 오류가 없다',
      (tester) async {
        tester.platformDispatcher.textScaleFactorTestValue = 1.25;
        addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
        await openAsMember(tester, size: size);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets('움직임 줄이기를 켜면 최근 추천 접고 펴기가 한 프레임에 끝난다', (tester) async {
    await pumpApp(
      tester,
      size: const Size(1440, 900),
      location: '/mypage',
      isStill: true,
    );
    await tapVisible(tester, find.text('로그인하고 보기'));
    await signIn(tester, asNewcomer: false);

    final rail = find.byType(MypageRail);
    Finder inRail(String text) =>
        find.descendant(of: rail, matching: find.text(text));

    expect(inRail('남현동').hitTestable(), findsOneWidget);

    await tester.tap(inRail('지역 분석'));
    await tester.pump();
    expect(inRail('남현동').hitTestable(), findsNothing);

    await tester.tap(inRail('지역 분석'));
    await tester.pump();
    expect(inRail('남현동').hitTestable(), findsOneWidget);
  });

  // 웹에서는 Enter가 ButtonActivateIntent로 온다. 테스트는 웹이 아니라서 신호를 직접 보낸다.
  testWidgets('웹의 Enter 신호로도 최근 추천이 열리고 핀이 고정된다', (tester) async {
    await openAsMember(tester, size: const Size(1440, 900));
    final namhyeon = chatOf(tester).recentsInOrder
        .firstWhere((entry) => entry.title.contains('남현동'));
    final title = find.descendant(
      of: find.byType(MypageRail),
      matching: find.text(namhyeon.title),
    );

    Actions.invoke(tester.element(title), const ButtonActivateIntent());
    await tester.pumpAndSettle();
    expect(findKo('남현동 지역 분석'), findsOneWidget);

    final pin = find.descendant(
      of: find.byKey(ValueKey<String>(namhyeon.id)),
      matching: find.byType(Tooltip),
    );
    Actions.invoke(tester.element(pin), const ButtonActivateIntent());
    await tester.pumpAndSettle();
    expect(
      chatOf(tester).recentsInOrder
          .firstWhere((entry) => entry.id == namhyeon.id)
          .isPinned,
      isTrue,
    );
  });
}
