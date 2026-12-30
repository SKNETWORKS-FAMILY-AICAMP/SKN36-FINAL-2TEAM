import 'dart:convert';

import 'package:escapehome/data/guest_session.dart';
import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/data/models/finance.dart';
import 'package:escapehome/data/models/life_type.dart';
import 'package:escapehome/data/models/recommendation.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:escapehome/screens/ui_041_chat/recommend_chat_controller.dart';
import 'package:escapehome/screens/ui_041_chat/region_card.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

/// 비회원 임시 보관(결정 24번). 확인 항목은 V21의 BL-041, FE-046을 따른다.
void main() {
  late MemoryStorage storage;
  late DateTime now;
  setUp(() {
    storage = MemoryStorage();
    now = DateTime(2026, 12, 23, 14);
  });
  GuestSession session() => guestSession(storage: storage, now: () => now);

  /// 새로고침하거나 나갔다 다시 들어온 것과 같다.
  Future<RecommendChatController> enter() async {
    final guest = session();
    addTearDown(guest.dispose);
    await guest.open();
    final chat = RecommendChatController(fakeRepositories(), guest);
    await chat.start();
    return chat;
  }

  Future<RecommendChatController> enterWithResult() async {
    final chat = await enter();
    for (final answer in talk) {
      await chat.send(answer);
    }
    await chat.submitReview();
    await chat.confirmLifeTypeAndRecommend();
    return chat;
  }

  group('이어서 하기', () {
    test('조건, 예산, 우선순위 순서, 추천 결과가 그대로 돌아온다', () async {
      final before = await enterWithResult();
      before.startEditing();
      await before.setPriorities([
        ScoreKind.housing,
        ScoreKind.commute,
        ScoreKind.infrastructure,
      ]);
      before.setLifeType(LifeType.pet, byHand: true);
      await before.submitReview();

      final after = await enter();
      expect(after.asksToResume, isTrue);
      expect(after.messages, isEmpty);
      expect(after.answers.hasAnyCondition, isFalse);

      await after.resume();
      for (final key in ConditionKey.values) {
        expect(after.answers.field(key).value, before.answers.field(key).value);
      }
      expect(after.answers.priorities, before.answers.priorities);
      expect(after.answers.weights, before.answers.weights);
      expect(after.answers.lifeType, LifeType.pet);
      expect(after.plan.maxRentWon, 1200000);
      expect(after.phase, RecommendPhase.ready);
      expect(_describe(after.result!), _describe(before.result!));
      // 되살린 결과의 번호로도 정책 화면에 넘길 동네를 찾는다.
      final first = before.result!.ranked.first;
      expect(after.result!.find(first.itemId)!.name, first.name);
    });

    test('이전 형식(우선순위 순서 없음)이 남아 있으면 추측하지 않고 순서를 다시 묻는다', () async {
      await enterWithResult();
      final saved = jsonDecode(storage.text!) as Map<String, dynamic>;
      final content = Map<String, dynamic>.from(saved['content'] as Map)
        ..remove('priorities');
      storage.text = jsonEncode({...saved, 'version': 3, 'content': content});

      final after = await enter();
      expect(after.asksToResume, isTrue);
      await after.resume();
      expect(after.answers.hasPriorities, isFalse);
      expect(after.question, ChatQuestion.priority);
      expect(after.phase, RecommendPhase.idle);
    });

    test('예전 형식(분류 단계만 있고 유형 미확인)이 남아 있으면 짐작하지 않고 유형을 다시 확인받는다', () async {
      await enterWithResult();
      final saved = jsonDecode(storage.text!) as Map<String, dynamic>;
      final content = Map<String, dynamic>.from(saved['content'] as Map)
        ..['life_type'] = null
        ..['life_levels'] = {'의료·건강': 'high'};
      storage.text = jsonEncode({...saved, 'version': 4, 'content': content});

      final after = await enter();
      expect(after.asksToResume, isTrue);
      await after.resume();
      expect(after.answers.lifeType, isNull);
      expect(after.isChoosingLifeType, isTrue);
      expect(after.phase, RecommendPhase.idle);
    });

    test('질문에 답하던 중에 나가도 답한 조건과 다음 질문이 돌아온다', () async {
      final before = await enter();
      for (final answer in talk.take(5)) {
        await before.send(answer);
      }
      final after = await enter();
      await after.resume();
      expect(after.answers.destination, '강남역');
      // 챗봇이 뽑은 값은 확인한 값으로 바뀌지 않는다.
      expect(after.answers.field(ConditionKey.destination).confirmed, isFalse);
      expect(after.question, ChatQuestion.commute);
      expect(after.messages.last.text, contains('강남역까지'));
    });

    test('랜딩에서 고른 출근지도 남는다', () async {
      final guest = session();
      addTearDown(guest.dispose);
      await RecommendChatController(
        fakeRepositories(),
        guest,
      ).startWith(ConditionKey.destination, '강남역');
      final after = await enter();
      await after.resume();
      expect(after.answers.destination, '강남역');
      expect(after.step, 0);
    });

    test('고르기 전에는 답변을 보낼 수 없다', () async {
      await enterWithResult();
      final after = await enter();
      await after.send('여의도역이요');
      expect(after.messages, isEmpty);
    });
  });

  group('보관하지 않는 것', () {
    test('사용자가 쓴 문장과 챗봇 말풍선은 기기에 없다', () async {
      final chat = await enter();
      for (final answer in talk) {
        await chat.send(answer);
      }
      await chat.submitReview();
      await chat.confirmLifeTypeAndRecommend();
      expect(storage.text, isNotNull);
      for (final message in chat.messages) {
        expect(storage.text, isNot(contains(message.text)));
      }
    });

    test('알아낸 조건이 하나도 없으면 첫 질문에서는 남기지 않는다', () async {
      await enter();
      expect(storage.text, isNull);
    });

    test('회원의 조건과 결과는 기기에 두지 않는다', () async {
      final guest = session();
      addTearDown(guest.dispose);
      final repositories = fakeRepositories();
      final chat = RecommendChatController(repositories, guest);
      await talkThrough(chat);
      expect(storage.text, isNotNull);
      await repositories.auth.completeSignUp();
      await chat.onSignedIn(keepsConditions: true);
      expect(storage.text, isNull);
      await chat.submitReview();
      await chat.confirmLifeTypeAndRecommend();
      expect(storage.text, isNull);
    });
  });

  test('가입할 때 수입·생활비·저축은 옮기고 모은 돈·비상금은 옮기지 않는다', () async {
    final guest = session();
    addTearDown(guest.dispose);
    final repositories = fakeRepositories();
    final chat = RecommendChatController(repositories, guest);
    await talkThrough(chat);
    chat.setFinance(
      chat.answers.finance
          .withValue(FinanceKey.savings, 15000000)
          .withValue(FinanceKey.reserve, 1000000),
    );
    await chat.submitReview();
    await chat.confirmLifeTypeAndRecommend();
    await repositories.auth.completeSignUp();
    await chat.onSignedIn(keepsConditions: true);
    for (final finance in [
      chat.answers.finance,
      (await repositories.records.recents()).single.answers.finance,
    ]) {
      expect(finance[FinanceKey.income], 2500000);
      expect(finance[FinanceKey.expenses], 800000);
      expect(finance[FinanceKey.savingGoal], 500000);
      expect(finance[FinanceKey.savings], isNull);
      expect(finance[FinanceKey.reserve], isNull);
    }
    expect(chat.reviewProblem, isNull);
  });

  group('삭제', () {
    test('새로 시작하면 바로 지운다', () async {
      await enterWithResult();
      final after = await enter();
      await after.startOver();
      expect(storage.text, isNull);
      expect(after.asksToResume, isFalse);
      expect(after.step, 0);
      expect(after.messages, isNotEmpty);
    });

    test('1시간이 되면 되살리지 않고 지운다', () async {
      await enterWithResult();
      now = now.add(const Duration(minutes: 59, seconds: 59));
      expect((await enter()).asksToResume, isTrue);
      now = now.add(const Duration(seconds: 1));
      expect((await enter()).asksToResume, isFalse);
      expect(storage.text, isNull);
    });

    test('이어서 할지 고르는 사이에 1시간이 지나면 보여 주지 않는다', () async {
      await enterWithResult();
      final after = await enter();
      now = now.add(const Duration(hours: 1));
      await after.resume();
      expect(after.answers.hasAnyCondition, isFalse);
      expect(after.messages.first.text, contains('1시간이 지나'));
      expect(after.step, 0);
    });

    test('보기만 하면 시간이 늘지 않고, 다시 추천받으면 늘어난다', () async {
      final chat = await enterWithResult();
      now = now.add(const Duration(minutes: 40));
      chat
        ..toggleOnlyEligible()
        ..showWholeSeoul(true);
      now = now.add(const Duration(minutes: 20));
      expect((await enter()).asksToResume, isFalse);

      chat.startEditing();
      await chat.submitReview();
      now = now.add(const Duration(minutes: 59));
      expect((await enter()).asksToResume, isTrue);
    });

    test('기기 시계가 보관한 때보다 이르면 지운다', () async {
      await enterWithResult();
      now = now.subtract(const Duration(minutes: 1));
      expect((await enter()).asksToResume, isFalse);
      expect(storage.text, isNull);
    });

    test('값이 깨졌거나 형식이 다르면 지우고 새로 시작한다', () async {
      await enterWithResult();
      final good = jsonDecode(storage.text!) as Map<String, dynamic>;
      for (final broken in [
        '{',
        '[]',
        '{}',
        jsonEncode({...good, 'version': 0}),
        jsonEncode({...good, 'saved_at': '어제'}),
        jsonEncode({
          ...good,
          'content': {...good['content'] as Map, 'weights': <int>[]},
        }),
        jsonEncode({
          ...good,
          'content': {
            ...good['content'] as Map,
            'result': {'items': 1},
          },
        }),
      ]) {
        storage.text = broken;
        final chat = await enter();
        expect(chat.asksToResume, isFalse, reason: broken);
        expect(chat.messages, isNotEmpty, reason: broken);
        expect(storage.text, isNull, reason: broken);
      }
    });
  });

  group('보관할 수 없는 기기', () {
    test('저장 공간이 모자라면 옛 값을 지우고 추천은 계속한다', () async {
      final chat = await enterWithResult();
      expect(chat.keepsOnDevice, isTrue);
      storage.full = true;
      chat
        ..startEditing()
        ..setCondition(ConditionKey.commute, 60);
      await chat.submitReview();
      expect(chat.phase, RecommendPhase.ready);
      expect(chat.keepsOnDevice, isFalse);
      expect(storage.text, isNull);
    });
  });

  for (final (name, size) in [('웹', webSize), ('모바일', mobileSize)]) {
    testWidgets('$name 폭: 먼저 묻고, 이어서 하면 결과를 보여 준다', (tester) async {
      await tester.runAsync(enterWithResult);
      await pumpApp(
        tester,
        size: size,
        location: '/chat/recommend',
        guest: session(),
      );
      expect(findKo('이전에 입력한 내용이 있어요'), findsOneWidget);
      // 다른 사람일 수 있으므로 고르기 전에는 조건도 결과도 보이지 않는다.
      expect(findKo('강남역'), findsNothing);
      expect(find.byType(RegionCard), findsNothing);
      expect(find.byType(TextField), findsNothing);

      await tapVisible(tester, find.text('이어서 하기'));
      expect(find.byType(RegionCard), findsNWidgets(3));
      expect(findKo('이 기기에만 최대 1시간 보관돼요'), findsWidgets);
    });
  }

  testWidgets('켜 둔 채 1시간이 지나면 기기에서만 지우고 화면은 그대로 둔다', (tester) async {
    await tester.runAsync(enterWithResult);
    await pumpApp(tester, location: '/chat/recommend', guest: session());
    await tapVisible(tester, find.text('이어서 하기'));
    expect(storage.text, isNotNull);

    now = now.add(const Duration(hours: 1));
    await tester.pump(const Duration(hours: 1));
    expect(storage.text, isNull);
    expect(find.byType(RegionCard), findsNWidgets(3));
  });

  testWidgets('랜딩의 예시 버튼으로 들어와도 먼저 묻는다', (tester) async {
    await tester.runAsync(enterWithResult);
    await pumpApp(tester, guest: session());
    await tapVisible(tester, find.text('강남역으로 출근해요'));
    expect(findKo('이전에 입력한 내용이 있어요'), findsOneWidget);
    await tapVisible(tester, find.text('지우고 새로 시작'));
    expect(chatOf(tester).step, 0);
    expect(find.widgetWithText(FilledButton, '보내기'), findsOneWidget);
  });

  testWidgets('보관할 수 없는 기기에는 보관한다고 안내하지 않는다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    expect(findKo('추천 결과는 저장되지 않아요'), findsOneWidget);
    expect(findKo('최대 1시간 보관'), findsNothing);
  });
}

/// 화면에 쓰는 값을 모두 글자로 늘어놓아 보관 전후를 비교한다.
List<Object?> _describe(RecommendationResult result) => [
  result.id,
  for (final list in [result.ranked, result.excluded, result.unverified])
    for (final r in list) ...[
      r.itemId, r.admCode, r.district, r.name, r.overallRank, r.totalScore, //
    ],
];
