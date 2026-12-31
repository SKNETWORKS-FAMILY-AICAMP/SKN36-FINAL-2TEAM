import 'package:escapehome/app/app_scope.dart';
import 'package:escapehome/app/theme.dart';
import 'package:escapehome/data/fake/fake_assistant_data.dart';
import 'package:escapehome/data/fake/fake_member_repositories.dart';
import 'package:escapehome/data/fake/fake_policy_repository.dart';
import 'package:escapehome/data/models/contract.dart';
import 'package:escapehome/data/models/policy.dart';
import 'package:escapehome/data/models/visit.dart';
import 'package:escapehome/screens/ui_033_assistant/assistant_controller.dart';
import 'package:escapehome/screens/ui_033_assistant/contract_flow.dart';
import 'package:escapehome/screens/ui_033_assistant/visit_card.dart';
import 'package:escapehome/screens/ui_041_chat/recommend_chat_controller.dart';
import 'package:escapehome/widgets/formatters.dart';
import 'package:escapehome/widgets/private_input.dart';
import 'package:escapehome/widgets/side_rail.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

AssistantController assistantOf(WidgetTester tester) =>
    tester.widget<AppScope>(find.byType(AppScope)).assistant;

Future<AssistantController> openAssistant(
  WidgetTester tester, {
  Size size = webSize,
  String location = '/chat/assistant',
}) async {
  await pumpApp(tester, size: size, location: location);
  return assistantOf(tester);
}

/// 옆 칸 안내에도 같은 말이 나오므로 점검표 안에서만 찾는다.
Finder markName(VisitMark mark) =>
    find.descendant(of: find.byType(VisitCard), matching: findKo(mark.label));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('긴 번호는 막고 날짜와 금액은 막지 않는다', () {
    expect(looksPrivatePaper('계좌는 110-234-567890'), isTrue);
    expect(looksPrivatePaper('주민번호: 비밀'), isTrue);
    expect(looksPrivatePaper('2027-01-01에 이사해요'), isFalse);
    expect(looksPrivatePaper('보증금 1,000만 원'), isFalse);
  });

  group('정책 조건', () {
    final policies = FakePolicyRepository(FakeAssistantData());
    Verdict of(PolicyCheck check, String label) =>
        check.rows.firstWhere((row) => row.label.contains(label)).verdict;

    test('나이가 확실히 다른 정책만 뺀다', () async {
      final all = await policies.list();
      expect(all.excluded, isEmpty);
      expect(all.possible.first.isOpen, isTrue);
      final young = await policies.list(ageBand: '19~24세');
      expect(young.excluded, isEmpty);
      final older = await policies.list(ageBand: '40세 이상');
      // 서울 월세지원은 군 복무로 42세까지 늘 수 있어 남는다.
      expect(older.possible.map((p) => p.id), contains('FHI_SEO_001'));
      expect(older.excluded.map((p) => p.id), contains('FHI_NAT_007'));
    });

    test('답하지 않은 조건은 확인 필요로 둔다', () async {
      final check = await policies.check('FHI_SEO_001', const {});
      expect(check.of(Verdict.no), isEmpty);
      expect(check.of(Verdict.yes), isEmpty);
    });

    test('예외가 있는 조건은 다른 답이어도 안 된다고 하지 않는다', () async {
      final check = await policies.check('FHI_SEO_001', const {
        'age': '25~29세',
        'homeless': 'NONE',
        'FHI_SEO_001.rent': 'no',
        'FHI_SEO_001.live': 'no',
        'FHI_SEO_001.out': 'no',
      });
      expect(of(check, '나이'), Verdict.yes);
      expect(of(check, '무주택'), Verdict.no);
      expect(of(check, '보증금·월세'), Verdict.unsure);
      expect(of(check, '서울 거주'), Verdict.no);
      expect(of(check, '제외 대상'), Verdict.yes);
    });

    test('결혼하면 두 사람의 소득으로 본다', () async {
      Future<Verdict> income(PolicyAnswers answers) async =>
          of(await policies.check('FHI_NAT_001', answers), '연소득');
      expect(await income({'income': 'LE_5000'}), Verdict.unsure);
      expect(
        await income({'marital': 'SINGLE', 'income': 'LE_5000'}),
        Verdict.yes,
      );
      expect(
        await income({
          'marital': 'MARRIED',
          'income': 'LE_3600',
          'coupleIncome': 'GT_8000',
        }),
        Verdict.no,
      );
      final married = await policies.check('FHI_NAT_001', const {
        'marital': 'MARRIED',
      });
      expect(married.questions.map((q) => q.id), contains('coupleIncome'));
      expect(married.questions.map((q) => q.id), isNot(contains('income')));
    });

    test('혼인은 본인이 모를 수 없어 모르겠어요를 두지 않는다', () async {
      final check = await policies.check('FHI_NAT_001', const {});
      final marital = check.questions.firstWhere((q) => q.id == 'marital');
      expect(marital.canBeUnsure, isFalse);
    });
  });

  group('계약서 확인', () {
    late ContractFlow flow;
    late List<String> said;
    setUp(() {
      said = [];
      flow = ContractFlow(fakeRepositories().contract, said.add);
    });
    tearDown(() => flow.dispose());

    Future<void> upload(SampleContract sample) async {
      flow
        ..setConsent(true)
        ..goToUpload()
        ..setSaysMasked(true);
      await flow.upload(sample);
    }

    test('동의하거나 가렸다고 하기 전에는 올릴 수 없다', () async {
      flow.goToUpload();
      expect(flow.step, ContractStep.start);
      flow
        ..setConsent(true)
        ..goToUpload();
      await flow.upload(SampleContract.masked);
      expect(flow.step, ContractStep.upload);
    });

    test('번호가 남으면 분석하지 않고 가릴 자리를 다시 알려 준다', () async {
      await upload(SampleContract.numbersLeft);
      expect(flow.canAnalyze, isFalse);
      await flow.analyze();
      expect(flow.step, ContractStep.mask);
      flow.maskOnceMore();
      expect(flow.maskAgain, hasLength(2));
      expect(flow.saysMasked, isFalse);
    });

    test('이름처럼 보이는 곳은 모두 골라야 분석한다', () async {
      await upload(SampleContract.nameLike);
      flow.setCleared(0, true);
      expect(flow.canAnalyze, isFalse);
      flow.setCleared(1, true);
      expect(flow.canAnalyze, isTrue);
    });

    test('바꿔 읽은 월세는 맞다고 해야 넘어간다', () async {
      await upload(SampleContract.masked);
      await flow.analyze();
      expect(flow.depositWon, 10000000);
      expect(flow.fieldProblem, contains('월세'));
      flow.confirmMoney(flow.read!.rent);
      expect(flow.fieldProblem, isNull);
      flow.confirmFields();
      expect(flow.step, ContractStep.clauses);
      flow.goToSchedule();
      expect(flow.suggestedReminder, DateTime(2028, 10, 2));
      flow.register(moveIn: flow.start!, remind: flow.suggestedReminder);
      expect(flow.confirmed!.rentWon, 600000);
    });

    test('금액이 다르게 읽히면 사용자가 고를 때까지 비워 둔다', () async {
      await upload(SampleContract.hardAmount);
      await flow.analyze();
      expect(flow.depositWon, isNull);
      expect(flow.fieldProblem, contains('보증금'));
      flow
        ..setDeposit(10000000)
        ..setRent(600000);
      expect(flow.fieldProblem, isNull);
    });

    test('확인하는 사이에 지우면 늦게 온 결과를 버린다', () async {
      flow
        ..setConsent(true)
        ..goToUpload()
        ..setSaysMasked(true);
      final work = flow.upload(SampleContract.masked);
      await flow.clear();
      await work;
      expect(flow.step, ContractStep.start);
      expect(flow.mask, isNull);
      expect(said, isEmpty);
    });
  });

  testWidgets('계약서를 끝까지 확인하고 기록을 지운다', (tester) async {
    final assistant = await openAssistant(tester);
    await tapVisible(tester, find.text('계약서 확인').first);
    expect(findKo('올리기 전에 알려 드려요'), findsOneWidget);
    await tapVisible(tester, findKo('계약서를 이렇게 쓰는 데 동의해요'));
    await tapVisible(tester, find.text('동의하고 다음으로'));
    await tapVisible(tester, findKo('여섯 가지를 모두 직접 가렸어요'));
    await tapVisible(tester, find.text('다 가린 예시'));
    await tapVisible(tester, find.text('분석 시작하기'));
    await tapVisible(tester, find.text('60만 원이 맞아요'));
    await tapVisible(tester, find.text('확인하고 특약 보기'));
    expect(findKo('수리비 부담의 근거'), findsOneWidget);
    await tapVisible(tester, find.text('계약 일정 등록하기'));
    await tapVisible(tester, find.text('예시 일정 등록하기'));
    expect(assistant.contract.step, ContractStep.done);
    expect(findKo('2028-10-02'), findsOneWidget);
    await tapVisible(tester, find.text('계약서 기록 지우기'));
    await tapVisible(tester, find.text('지우기'));
    expect(assistant.contract.step, ContractStep.start);
  });

  testWidgets('법률 질문은 근거와 함께 답하고 없으면 상담을 안내한다', (tester) async {
    final assistant = await openAssistant(tester);
    await tapVisible(tester, find.text('법률 질문').first);
    await tapVisible(tester, find.text('월세 인상'));
    expect(findKo('주택임대차보호법 제7조'), findsWidgets);
    expect(find.text('시행 2026-01-02'), findsWidgets);
    await tapVisible(tester, find.text('근거를 못 찾은 예시'));
    expect(assistant.foundNothing, isTrue);
    expect(findKo('답을 찾지 못했어요'), findsOneWidget);
    expect(findKo('근거 부족'), findsWidgets);
  });

  testWidgets('정책 조건을 확인하고 서류까지 이어서 본다', (tester) async {
    final assistant = await openAssistant(
      tester,
      location: '/chat/assistant?topic=policy',
    );
    expect(assistant.task, HelpTask.policy);
    // 비회원도 목록과 공식 사이트 안내는 보고, 내 답과 견주려면 로그인한다.
    expect(find.text('공식 사이트 안내'), findsWidgets);
    await tapVisible(tester, find.text('해당하는지 확인하기').first);
    expect(findKo('해당하는지 확인하려면 로그인해 주세요'), findsOneWidget);
    expect(assistant.policy.selected, isNull);
    await signIn(tester);
    expect(assistant.policy.selected, isNotNull);
    await tapVisible(tester, find.text('확인 결과 보기'));
    expect(findKo('지원 여부는 신청을 받은 기관이'), findsOneWidget);
    await tapVisible(tester, find.widgetWithText(TextButton, '저장하기'));
    expect(findKo('1년이 지나면 그대로인지 다시 물어요'), findsOneWidget);
    await tapVisible(tester, find.text('동의하고 저장하기'));
    expect(findKo('확인한 날짜 ${formatDate(DateTime.now())}'), findsOneWidget);
    await tapVisible(tester, find.text('필요한 서류 보기'));
    expect(findKo('모두 내는 서류'), findsOneWidget);
    await tapVisible(tester, find.byType(CheckboxListTile).first);
    expect(findKo('중 1가지 준비했어요'), findsOneWidget);
    await tapVisible(tester, find.text('체크리스트 PDF 저장 · 출력'));
    expect(find.text('신청 준비 체크리스트'), findsWidgets);
  });

  testWidgets('저장한 지 1년이 지난 답은 그대로인지 다시 묻는다', (tester) async {
    var today = DateTime.now().subtract(const Duration(days: 400));
    final profile = FakeProfileRepository(now: () => today);
    await profile.savePolicyInfo({'marital': 'SINGLE'});
    today = DateTime.now();
    await pumpApp(
      tester,
      location: '/chat/assistant?topic=policy',
      repositories: fakeRepositories(profile: profile),
    );
    final policy = assistantOf(tester).policy;
    await tapVisible(tester, find.text('해당하는지 확인하기').first);
    await signIn(tester, asNewcomer: false);
    expect(findKo('저장한 답이 지금도 그대로인가요?'), findsOneWidget);
    await tapVisible(tester, find.text('그대로예요'));
    expect(findKo('저장한 답이 지금도 그대로인가요?'), findsNothing);
    expect(policy.info!.answers, {'marital': 'SINGLE'});
    expect(policy.isInfoOld, isFalse);
  });

  testWidgets('관심 정책은 로그인한 뒤에 저장한다', (tester) async {
    final assistant = await openAssistant(
      tester,
      location: '/chat/assistant?topic=policy',
    );
    await tapVisible(tester, find.text('관심 정책으로 저장').first);
    expect(assistant.policy.saved, isEmpty);
    await signIn(tester);
    expect(assistant.policy.saved, hasLength(1));
    expect(find.text('관심 정책에서 빼기'), findsOneWidget);
  });

  testWidgets('점검표는 차례대로 하나씩 표시한다', (tester) async {
    final assistant = await openAssistant(tester);
    await tapVisible(tester, find.text('점검표 쓰기').first);
    await tapVisible(tester, find.text('점검표 만들기'));
    final flow = assistant.visit;
    const first = (stage: VisitStage.before, index: 0);
    const second = (stage: VisitStage.before, index: 1);
    // 고르는 이름은 맨 위에 한 번만 나오고, 줄마다 빈 칸 세 개가 있다.
    for (final mark in VisitMark.values) {
      expect(markName(mark), findsOneWidget);
    }
    final rowCount = VisitStage.before.items.length;
    expect(
      find.byType(Checkbox),
      findsNWidgets(rowCount * VisitMark.values.length),
    );
    Finder firstRowBox(VisitMark mark) => find.byType(Checkbox).at(mark.index);
    expect(flow.canMark(first), isTrue);
    expect(flow.canMark(second), isFalse);
    await tapVisible(tester, firstRowBox(VisitMark.again));
    expect(flow.current!.marks[first], VisitMark.again);
    expect(flow.canMark(second), isTrue);
    expect(findKo('다시 볼 것 1개'), findsOneWidget);
    // 다른 칸은 먼저 풀어야 고를 수 있다.
    await tapVisible(tester, firstRowBox(VisitMark.checked));
    expect(flow.current!.marks[first], VisitMark.again);
    await tapVisible(tester, firstRowBox(VisitMark.again));
    expect(flow.current!.marks, isEmpty);

    await tester.enterText(find.byType(TextField), '010-1234-5678로 연락');
    await tester.pumpAndSettle();
    expect(flow.current!.notes, isEmpty);
    await tester.enterText(find.byType(TextField), '낮에 다시 보기');
    expect(flow.current!.notes, '낮에 다시 보기');

    await tapVisible(tester, find.text('보는 중 점검하기'));
    await tapVisible(tester, find.text('본 뒤 점검하기'));
    await tapVisible(tester, find.text('점검 마치기'));
    expect(findKo('낮에 다시 보기'), findsOneWidget);
    await tapVisible(tester, find.text('점검표 목록'));
    expect(findKo('어느 집의 점검표를 볼까요?'), findsOneWidget);
  });

  for (final width in [360.0, 390.0, 1000.0, 1440.0]) {
    testWidgets('점검표의 이름과 빈 칸이 줄을 맞춘다 ($width)', (tester) async {
      final semantics = tester.ensureSemantics();
      final assistant = await openAssistant(tester, size: Size(width, 844));
      await settle(tester, assistant.visit.create(dong: '화양동'));
      assistant.open(HelpTask.visit);
      await tester.pumpAndSettle();
      for (final mark in VisitMark.values) {
        final box = find.byType(Checkbox).at(mark.index);
        expect(
          tester.getCenter(box).dx,
          moreOrLessEquals(tester.getCenter(markName(mark)).dx, epsilon: 1),
        );
        // 이름은 위에만 보이지만 칸마다 문항과 함께 읽어 준다.
        final label = '${VisitStage.before.items.first}, ${mark.label}';
        final area = tester.getSize(find.bySemanticsLabel(label));
        expect(area.width, greaterThanOrEqualTo(44));
        expect(area.height, greaterThanOrEqualTo(44));
      }
      expect(tester.takeException(), isNull);
      semantics.dispose();
    });
  }

  testWidgets('일을 고르면 방금 고른 말이 맨 위로 온다', (tester) async {
    final assistant = await openAssistant(tester, size: const Size(390, 844));
    final top = tester.getTopLeft(find.byType(SingleChildScrollView).last).dy;
    // 서류 목록은 늦게 와서 카드가 나중에 길어진다.
    for (final task in [HelpTask.contract, HelpTask.documents]) {
      await settle(tester, Future.sync(() => assistant.open(task)));
      await tester.pumpAndSettle();
      final said = tester.getTopLeft(findKo(task.title).first).dy;
      expect(said - top, inInclusiveRange(0, 40), reason: task.title);
    }
  });

  testWidgets('개인정보는 남기지 않고 추천 이야기는 옮길지 묻는다', (tester) async {
    final assistant = await openAssistant(tester);
    final before = assistant.messages.length;
    await tester.enterText(find.byType(TextField), '계좌는 110-234-567890이에요');
    await tapVisible(tester, find.text('보내기'));
    expect(assistant.messages, hasLength(before));
    expect(findKo('개인정보는 남기지 않았어요'), findsOneWidget);
    await tester.enterText(find.byType(TextField), '동네 추천해 주세요');
    await tapVisible(tester, find.text('보내기'));
    expect(findKo('추천 챗봇으로 옮길까요?'), findsOneWidget);
    await tapVisible(tester, find.text('여기 있기'));
    expect(assistant.messages.last.text, contains('여기서 계속할게요'));
  });

  testWidgets('옮긴 조건은 도우미에서 지워도 추천 챗봇에 남는다', (tester) async {
    final chat = await openReview(tester);
    final assistant = assistantOf(tester);
    await confirmReviewAndLifeType(tester);
    await settle(tester, chat.send('계약서를 확인하고 싶어요'));
    await tapVisible(tester, find.text('도우미 챗봇으로 옮기기'));
    await tapVisible(tester, find.text('옮기기'));
    expect(chat.phase, isNot(RecommendPhase.failed));
    expect(assistant.imported, isNotEmpty);
    expect(findKo('추천 챗봇에서 가져온 조건'), findsOneWidget);
    await tapVisible(tester, find.text('모두 지우기'));
    expect(assistant.imported, isEmpty);
    expect(chat.answers.hasAnyCondition, isTrue);
  });

  for (final width in [360.0, 390.0, 800.0, 1000.0, 1200.0, 1440.0]) {
    testWidgets('너비 $width에서 다섯 가지 일이 넘치지 않는다', (tester) async {
      final assistant = await openAssistant(tester, size: Size(width, 844));
      for (final task in HelpTask.values) {
        assistant.open(task);
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull, reason: task.title);
      }
      await settle(tester, assistant.openPolicy('FHI_NAT_008'));
      assistant.policy.showResult();
      await tester.pumpAndSettle();
      await settle(tester, assistant.openPapers('FHI_NAT_007'));
      assistant.open(HelpTask.contract);
      final flow = assistant.contract
        ..setConsent(true)
        ..goToUpload()
        ..setSaysMasked(true);
      for (final sample in SampleContract.values) {
        await settle(tester, flow.upload(sample));
        expect(tester.takeException(), isNull, reason: sample.label);
      }
      await settle(tester, flow.upload(SampleContract.hardAmount));
      await settle(tester, flow.analyze());
      expect(tester.takeException(), isNull);
      await settle(tester, assistant.visit.create(dong: '화양동'));
      assistant.open(HelpTask.visit);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('도우미 왼쪽 메뉴를 키보드로 고르고 Enter를 누르면 그 화면으로 바뀐다', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.windows;
    try {
      final assistant = await openAssistant(
        tester,
        size: const Size(1440, 900),
      );
      final rail = find.byType(ChatSideRail);
      Finder inRail(String text) =>
          find.descendant(of: rail, matching: find.text(text));
      Finder menuRings() => find.descendant(
        of: rail,
        matching: find.byWidgetPredicate((w) {
          if (w is! DecoratedBox ||
              w.position != DecorationPosition.foreground) {
            return false;
          }
          final d = w.decoration;
          return d is BoxDecoration &&
              d.borderRadius == BorderRadius.circular(4) &&
              d.border == Border.all(color: AppColors.green, width: 2);
        }),
      );

      // 마우스로 눌렀을 때는 초록 테두리가 나오지 않는다.
      await tester.tap(inRail('계약서 확인'));
      await tester.pumpAndSettle();
      expect(assistant.task, HelpTask.contract);
      expect(menuRings(), findsNothing);

      // 키보드 Tab으로 다음 메뉴(법률 질문)로 옮기면 테두리가 보이고 Enter로 열린다.
      Focus.of(tester.element(inRail('계약서 확인'))).requestFocus();
      await tester.pumpAndSettle();
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pumpAndSettle();
      expect(menuRings(), findsOneWidget);

      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expect(assistant.task, HelpTask.legal);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });

  // 웹에서는 Enter가 ButtonActivateIntent로 온다. 테스트는 웹이 아니라서 신호를 직접 보낸다.
  testWidgets('웹의 Enter 신호로도 도우미 왼쪽 메뉴가 바뀐다', (tester) async {
    final assistant = await openAssistant(tester, size: const Size(1440, 900));
    final legal = find.descendant(
      of: find.byType(ChatSideRail),
      matching: find.text('법률 질문'),
    );

    Actions.invoke(tester.element(legal), const ButtonActivateIntent());
    await tester.pumpAndSettle();
    expect(assistant.task, HelpTask.legal);
  });
}
