import 'dart:async';

import 'package:escapehome/data/api/api_envelope.dart';
import 'package:escapehome/data/api/recommendation_mapper.dart';
import 'package:escapehome/data/fake/fake_chat_repository.dart';
import 'package:escapehome/data/fake/fake_plan_repository.dart';
import 'package:escapehome/data/fake/fake_recommendation_repository.dart';
import 'package:escapehome/data/models/answers.dart';
import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/data/models/finance.dart';
import 'package:escapehome/data/models/recommendation.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:escapehome/widgets/private_input.dart';
import 'package:escapehome/screens/ui_041_chat/recommend_chat_controller.dart';
import 'package:escapehome/widgets/formatters.dart';
import 'package:flutter_test/flutter_test.dart';

import 'helpers.dart';

/// 끝나는 때를 테스트가 정하는 예산 계산.
class _HeldPlanRepository implements PlanRepository {
  final replies = <Completer<FinanceSummary?>>[];

  @override
  Future<FinanceSummary?> calculateFinance(
    FinanceInput input,
    RecommendRequest request,
  ) {
    final reply = Completer<FinanceSummary?>();
    replies.add(reply);
    return reply.future;
  }

  @override
  Future<RentPlan> compareRent(
    FinanceInput input,
    RecommendRequest request,
  ) async => RentPlan.unknown;
}

void main() {
  final recommendation = FakeRecommendationRepository(
    isMember: () => true,
    stageDelay: Duration.zero,
  );
  Future<RecommendationResult> recommend(int limit, [Weights? weights]) =>
      recommendation.recommend(
        RecommendRequest(
          destination: '강남역',
          commuteLimitMinutes: limit,
          depositMaxWon: 10000000,
          rentMaxWon: 650000,
        ),
        weights ?? Weights.standard,
      );

  group('추천', () {
    test('희망 통근을 넘는 동은 빼고, 미확인 동은 따로 둔다', () async {
      final result = await recommend(45);
      expect(
        result.ranked.every((r) => r.detail!.commute.averageMinutes! <= 45),
        isTrue,
      );
      expect(
        result.excluded.every((r) => r.detail!.commute.averageMinutes! > 45),
        isTrue,
      );
      expect(result.excluded.map((r) => r.name), contains('가양2동'));
      expect(result.unverified, isNotEmpty);
      expect(result.unverified.any((r) => r.detail!.commute.verified), isFalse);
      expect(result.unverified.every((r) => r.totalScore == null), isTrue);
    });

    test('점수는 0~100이고 더한 몫의 합과 같으며 큰 순서로 놓인다', () async {
      final ranked = (await recommend(45)).ranked;
      for (final region in ranked) {
        final sum = region.detail!.contributions.values.reduce((a, b) => a + b);
        expect(region.totalScore, closeTo(sum, 1e-9));
        expect(region.totalScore, inInclusiveRange(0, 100));
      }
      final scores = [for (final r in ranked) r.totalScore!];
      expect(scores, [...scores]..sort((a, b) => b.compareTo(a)));
      expect(ranked.first.name, '신길7동');
      expect(ranked.first.totalScore!.round(), 73);
    });

    test('소개 영상과 같은 조건이면 영상과 같은 세 동과 숫자가 나온다', () async {
      final result =
          await FakeRecommendationRepository(
            isMember: () => true,
            stageDelay: Duration.zero,
          ).recommend(
            const RecommendRequest(
              destination: '강남역',
              commuteLimitMinutes: 40,
              depositMaxWon: 10000000,
              rentMaxWon: 650000,
              housingTypes: ['오피스텔', '빌라', '단독·다가구'],
              lifeLevels: {'의료·건강': LifeLevel.high, '생활편의': LifeLevel.high},
            ),
            const Weights(housing: 25, commute: 55, infrastructure: 20),
          );
      expect(
        [
          for (final region in result.ranked.take(3))
            (
              region.name,
              region.totalScore!.round(),
              region.detail!.commute.averageMinutes!.round(),
              region.detail!.rentWon,
              region.detail!.matchingTrades,
            ),
        ],
        [
          ('도곡1동', 68, 19, 610000, 49),
          ('남현동', 67, 19, 580000, 233),
          ('신길7동', 66, 39, 400000, 35),
        ],
      );
      expect(
        result.ranked.take(3).any((region) => region.detail!.isFictional),
        isFalse,
      );
      expect(result.ranked[3].detail!.isFictional, isTrue);
    });

    test('통근 비중을 높이면 가까운 동이, 주거비를 높이면 싼 동이 올라온다', () async {
      final commute = await recommend(
        45,
        const Weights(housing: 0, commute: 100, infrastructure: 0),
      );
      final housing = await recommend(
        45,
        const Weights(housing: 100, commute: 0, infrastructure: 0),
      );
      expect(commute.ranked.first.name, '도곡1동');
      expect(
        housing.ranked.first.detail!.rentWon,
        lessThan(commute.ranked.first.detail!.rentWon!),
      );
    });

    test('비중은 합계가 아니라 비율로 계산한다', () async {
      final a = await recommend(45);
      final b = await recommend(
        45,
        const Weights(housing: 90, commute: 70, infrastructure: 40),
      );
      expect(
        b.ranked.first.totalScore,
        closeTo(a.ranked.first.totalScore!, 1e-9),
      );
    });

    test('조건 안에서만 보기는 거래 10건 미만인 동을 거른다', () async {
      final result = await recommend(90);
      int fewest(List<RecommendedRegion> regions) => regions
          .map((region) => region.detail!.matchingTrades)
          .reduce((a, b) => a < b ? a : b);
      expect(fewest(result.top(count: 999)), lessThan(10));
      expect(
        fewest(result.top(onlyEligible: true, count: 999)),
        greaterThanOrEqualTo(10),
      );
    });

    test('비중이 모두 0이면 실패로 알려 준다', () {
      expect(
        recommend(45, const Weights(housing: 0, commute: 0, infrastructure: 0)),
        throwsA(
          isA<DataException>().having((e) => e.code, 'code', 'INVALID_WEIGHTS'),
        ),
      );
    });

    test('실패 응답은 서버 문구 대신 안내 문구로 바꾼다', () {
      expect(
        () => unwrapEnvelope({
          'success': false,
          'error': {'code': 'X', 'message': 'internal'},
        }),
        throwsA(
          isA<DataException>().having(
            (e) => e.message,
            'message',
            isNot(contains('internal')),
          ),
        ),
      );
    });
  });

  test('형식이 다른 응답은 다시 시도할 수 있는 실패로 바꾼다', () {
    expect(
      () => recommendationFromJson({
        'recommendation_id': 'r-1',
        'items': [
          {'item_id': 'i-1'},
        ],
      }),
      throwsA(isA<DataException>()),
    );
  });

  group('늦게 끝난 계산', () {
    test('먼저 보낸 예산 계산이 나중에 끝나도 새 결과를 덮지 않는다', () async {
      final plan = _HeldPlanRepository();
      final chat = RecommendChatController(
        fakeRepositories(plan: plan),
        guestSession(),
      );
      chat
        ..setFinance(const FinanceInput({FinanceKey.income: 2000000}))
        ..setFinance(const FinanceInput({FinanceKey.income: 3000000}));
      final [older, newer] = plan.replies;
      newer.complete(const FinanceSummary(remainingWon: 70));
      older.complete(const FinanceSummary(remainingWon: 50));
      await pumpEventQueue();
      expect(chat.financeSummary!.remainingWon, 70);
    });

    test('계산하는 동안 처음부터 다시 하면 옛 결과를 쓰지 않는다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await talkThrough(chat);
      final running = chat.submitReview();
      await chat.startOver();
      await running;
      expect(chat.result, isNull);
      expect(chat.phase, RecommendPhase.idle);
    });
  });

  group('답변 읽기', () {
    const chat = FakeChatRepository(delay: Duration.zero);
    Future<ChatReply> reply(ChatQuestion question, String text) =>
        chat.interpret(text, TalkContext(question: question));
    Future<Object?> read(ChatQuestion question, String text) async =>
        (await reply(question, text)).values[question.keys.single];

    test('출근하는 곳', () async {
      for (final (text, expected) in [
        ('강남역이요', '강남역'),
        ('저는 여의도역으로 출근해요', '여의도역'),
        ('모르는회사', null),
      ]) {
        expect(await read(ChatQuestion.place, text), expected, reason: text);
      }
    });

    test('시간', () async {
      for (final (text, expected) in [
        ('45분 안이면 좋겠어요', 45),
        ('1시간이요', 60),
        ('0분', null),
        ('500분', null),
        ('적당히', null),
      ]) {
        expect(await read(ChatQuestion.commute, text), expected, reason: text);
      }
    });

    test('금액', () async {
      for (final (question, text, expected) in [
        (ChatQuestion.income, '250만 원 정도예요', 2500000),
        (ChatQuestion.deposit, '1,000만 원이요', 10000000),
        (ChatQuestion.deposit, '1억이요', 100000000),
        (ChatQuestion.rent, '60', 600000),
      ]) {
        expect(await read(question, text), expected, reason: text);
      }
    });

    test('한 번에 두 가지를 말하면 둘 다 알아듣는다', () async {
      final heard = (await reply(ChatQuestion.place, '강남역 40분까지요')).values;
      expect(heard[AnswerKey.destination], '강남역');
      expect(heard[AnswerKey.commute], 40);
    });

    test('시설: 스터디카페를 카페로 세지 않고, 없다는 답은 빈 목록이다', () async {
      expect(await read(ChatQuestion.facilities, '스터디카페요'), ['스터디카페']);
      expect(await read(ChatQuestion.facilities, '꼭 필요한 곳은 없어요'), isEmpty);
    });

    test('이 챗봇이 하지 않는 일을 가려낸다', () async {
      for (final (text, intent) in [
        ('매물 찾아 줘', ReplyIntent.unsupportedSearch),
        ('계약서를 확인하고 싶어요', ReplyIntent.assistantTopic),
        ('말하고 싶지 않아요', ReplyIntent.declined),
        ('잘 모르겠어요', ReplyIntent.skip),
        ('나중에 적을게요', ReplyIntent.skip),
      ]) {
        expect((await reply(ChatQuestion.income, text)).intent, intent);
      }
    });
  });

  group('형편에 맞춘 월세', () {
    Future<RecommendChatController> upToRent(String income) async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await chat.start();
      for (final answer in [income, ...talk.skip(1).take(7)]) {
        await chat.send(answer);
      }
      return chat;
    }

    test('시세보다 적으면 방향을 고르게 하고, 저렴한 동네를 고르면 주거비를 높인다', () async {
      final chat = await upToRent('180만 원이요');
      expect(chat.plan.level, RentLevel.short);
      expect(chat.examples.first, '저렴한 동네 위주로 볼게요');
      await chat.send(chat.examples.first);
      expect(chat.answers.rentWon, 500000);
      await chat.send('편의점과 카페요');
      // 가장 중요한 것은 이미 정해졌으므로 묻지 않는다.
      expect(chat.questionsDone, isTrue);
      expect(chat.answers.weights.housing, greaterThan(50));
    });

    test('수입을 미루면 낼 수 있는 월세를 계산하지 않고, 적을 때까지 추천하지 않는다', () async {
      final chat = await upToRent('말하고 싶지 않아요');
      expect(chat.plan.level, RentLevel.unknown);
      expect(chat.plan.maxRentWon, isNull);
      await chat.send('60만 원이요');
      expect(chat.answers.rentWon, 600000);

      await chat.send('헬스장이랑 마트요');
      await chat.send('출퇴근이 편한 거요');
      expect(chat.reviewProblem, ReviewProblem.income);
      await chat.submitReview();
      expect(chat.phase, RecommendPhase.idle);
      chat.setFinance(chat.answers.finance.withValue(FinanceKey.income, 0));
      expect(chat.reviewProblem, isNull);
    });

    test('희망 통근 안에 거래가 적으면 서울 전체와 견주지 않고 낼 수 있는 월세만 말한다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await chat.start();
      for (final answer in talk.take(6)) {
        await chat.send(answer);
      }
      await chat.send('5분까지요');
      await chat.send('크기는 상관없어요');
      expect(chat.plan.level, RentLevel.noMarket);
      expect(chat.plan.marketRentWon, isNull);
      expect(chat.plan.noMarketReason, NoMarketReason.fewTrades);
      final asked = chat.messages.last.text;
      expect(asked, contains('월세 120만 원까지 낼 수 있어요'));
      expect(asked, contains('거래가 적어서 시세와 견주지 못했어요'));
      expect(asked, isNot(contains('부족')));
      expect(chat.examples, ['120만 원까지 괜찮아요']);
    });

    test('출근하는 곳을 모르면 시세와 견주지 않은 까닭을 말한다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await chat.start();
      for (final answer in talk.take(5)) {
        await chat.send(answer);
      }
      await chat.send('아직 정해지지 않았어요');
      await chat.send('40분까지요');
      await chat.send('크기는 상관없어요');
      expect(chat.plan.noMarketReason, NoMarketReason.commuteUnknown);
      expect(chat.messages.last.text, contains('다 듣지 못해서 시세와 견주지'));
    });

    test('저축은 0원도 답이고, 비워 두면 추천하지 않는다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await talkThrough(chat);
      final finance = chat.answers.finance;
      chat.setFinance(finance.withValue(FinanceKey.savingGoal, null));
      expect(chat.reviewProblem, ReviewProblem.savingGoal);
      chat.setFinance(finance.withValue(FinanceKey.savingGoal, 0));
      expect(chat.reviewProblem, isNull);
    });
  });

  group('회원의 최근 추천', () {
    Future<PastRecommendation> make(int number) async => PastRecommendation(
      id: 'r-$number',
      madeAt: DateTime(2026, 12, 26),
      answers: Answers(),
      result: await recommend(40),
      shown: (await recommend(40)).top(),
    );

    test('10개까지 남고, 고정은 5개까지다', () async {
      final records = fakeRepositories().records;
      for (var i = 0; i < 6; i++) {
        await records.save(await make(i));
      }
      for (var i = 0; i < 6; i++) {
        expect(await records.setPinned('r-$i', pinned: true), i < 5);
      }
      for (var i = 6; i < 20; i++) {
        await records.save(await make(i));
      }
      final ids = [for (final item in await records.recents()) item.id];
      expect(ids, hasLength(15));
      expect(ids, containsAll(['r-0', 'r-4', 'r-19']));
      expect(ids, isNot(contains('r-5')));
    });
  });

  group('예산', () {
    final plan = FakePlanRepository();
    test('값이 모두 있으면 계산한다', () async {
      final s = (await plan.calculateFinance(
        const FinanceInput({
          FinanceKey.income: 2500000,
          FinanceKey.expenses: 1000000,
          FinanceKey.savingGoal: 300000,
          FinanceKey.savings: 15000000,
          FinanceKey.initialExtra: 1000000,
          FinanceKey.reserve: 1000000,
        }),
        const RecommendRequest(depositMaxWon: 10000000, rentMaxWon: 600000),
      ))!;
      expect(s.remainingWon, 900000);
      expect(s.afterSavingWon, 600000);
      expect(s.maxRentWon, 1200000);
      expect(s.preparationWon, 11000000);
      expect(s.shortageWon, 0);
    });

    test('모르는 값을 0으로 보지 않는다', () async {
      final s = (await plan.calculateFinance(
        const FinanceInput({FinanceKey.income: 2500000}),
        const RecommendRequest(depositMaxWon: 0, rentMaxWon: 600000),
      ))!;
      expect(s.remainingWon, isNull);
      expect(s.preparationWon, isNull);
    });
  });

  test('금액 글자 바꾸기', () {
    expect(formatManwon(null), '미확인');
    expect(formatManwon(0), '0만 원');
    expect(formatManwon(10000000), '1,000만 원');
    expect(formatManwon(605000), '60.5만 원');
    expect(formatManwon(-150000), '-15만 원');
    expect(parseManwon('1,000'), 10000000);
    expect(parseManwon('60.5'), 605000);
    expect(parseManwon('-1'), isNull);
    expect(parseManwon('많이'), isNull);
  });

  test('개인정보로 보이는 글만 막는다', () {
    for (final text in [
      '010-0000-0000',
      '000000-1000000',
      '테헤란로 123',
      '신림동 12-34',
      '제 이름은 홍길동',
    ]) {
      expect(looksPrivate(text), isTrue, reason: text);
    }
    for (final text in [
      '강남역으로 30분',
      '월세로 60',
      '보증금 1,000만 원에 월세 60만 원이요',
      '저는 직장인입니다',
    ]) {
      expect(looksPrivate(text), isFalse, reason: text);
    }
  });
}
