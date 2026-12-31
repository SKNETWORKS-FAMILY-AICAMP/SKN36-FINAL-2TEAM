import 'package:escapehome/data/models/answers.dart';
import 'package:escapehome/data/models/finance.dart';
import 'package:escapehome/screens/ui_004_mypage/analysis_target.dart';
import 'package:escapehome/screens/ui_004_mypage/compare_section.dart';
import 'package:escapehome/screens/ui_004_mypage/report.dart';
import 'package:escapehome/widgets/seoul_map/seoul_map_view.dart';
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
    await tapVisible(tester, find.byTooltip('고정하기'));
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
}
