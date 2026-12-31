import 'dart:async';

import 'package:escapehome/data/api/api_envelope.dart';
import 'package:escapehome/data/api/recommendation_mapper.dart';
import 'package:escapehome/data/fake/fake_chat_repository.dart';
import 'package:escapehome/data/fake/fake_plan_repository.dart';
import 'package:escapehome/data/fake/fake_recommendation_repository.dart';
import 'package:escapehome/data/fake/fake_talk_reader.dart';
import 'package:escapehome/data/models/answers.dart';
import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/data/models/finance.dart';
import 'package:escapehome/data/models/life_type.dart';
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

  test("'정한 게 없어요'는 0원이 아니라 모르는 값으로 둔다", () {
    final unknown = readTalk('보증금은 아직 정한 게 없어요', const []).values;
    expect(unknown, isNot(contains(AnswerKey.deposit)));
    final none = readTalk('보증금이 없어서 걱정이에요', const []).values;
    expect(none[AnswerKey.deposit], 0);
  });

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

    test('소개 영상과 같은 실제 세 동 자료로 생활유형 가중치를 적용해 계산한다', () async {
      final result =
          await FakeRecommendationRepository(
            isMember: () => true,
            stageDelay: Duration.zero,
          ).recommend(
            RecommendRequest(
              destination: '강남역',
              commuteLimitMinutes: 40,
              depositMaxWon: 10000000,
              rentMaxWon: 650000,
              housingTypes: const ['오피스텔', '빌라', '단독·다가구'],
              facilityWeights: LifeType.health.facilityWeights,
            ),
            const Weights(housing: 25, commute: 55, infrastructure: 20),
          );
      expect(
        [
          for (final region in result.ranked.take(3))
            (
              region.name,
              region.detail!.commute.averageMinutes!.round(),
              region.detail!.rentWon,
              region.detail!.matchingTrades,
            ),
        ],
        [
          ('도곡1동', 19, 610000, 49),
          ('남현동', 19, 580000, 233),
          ('신길7동', 39, 400000, 35),
        ],
      );
      expect(
        result.ranked.take(3).any((region) => region.detail!.isFictional),
        isFalse,
      );
      expect(result.ranked[3].detail!.isFictional, isTrue);
    });

    test('생활유형 10종의 분류별 가중치 합은 모두 100이고 시설별 비중 합은 1이다', () {
      for (final type in LifeType.values) {
        final categorySum = type.categoryPercentages.values.reduce(
          (a, b) => a + b,
        );
        expect(categorySum, closeTo(100.0, 1e-9), reason: type.label);

        final facilityWeights = type.facilityWeights;
        expect(facilityWeights.containsKey(facilityWithoutData), isFalse);
        final facilitySum = facilityWeights.values.reduce((a, b) => a + b);
        expect(facilitySum, closeTo(1.0, 1e-9), reason: type.label);
      }
      // 여가·문화의 쇼핑은 자료가 없으므로 오락시설 하나가 여가·문화 비중 전체(40%)를 갖는다.
      expect(LifeType.leisure.facilityWeights['오락시설'], closeTo(0.40, 1e-9));
      // 다 주세요 인간은 일곱 분류를 정확히 1/7씩 나눈다.
      expect(
        LifeType.balanced.categoryPercentages['반려동물'],
        closeTo(100 / 7, 1e-9),
      );
      expect(LifeType.balanced.facilityWeights['동물병원'], closeTo(1 / 7, 1e-9));
    });

    test('생활유형 분류는 강조(가장·제일)와 나중 말을 따르고 부정어나 분류 제외를 구별한다', () async {
      const repo = FakeChatRepository(delay: Duration.zero);

      // 1) '제일' 강조가 붙은 쪽을 고른다.
      final emphasized = await repo.readLifeType(const [
        LifeSource(LifeSourceKind.facilities, '카페도 가지만 헬스장 운동이 제일 중요해요'),
      ]);
      expect(emphasized.type, LifeType.health);

      // 2) 강조가 없으면 더 나중에 말한 선호를 고른다.
      final later = await repo.readLifeType(const [
        LifeSource(LifeSourceKind.facilities, '헬스장도 가끔 가요'),
        LifeSource(LifeSourceKind.note, '요즘은 스터디카페에서 공부해요'),
      ]);
      expect(later.type, LifeType.growth);

      // 3) '강아지는 안 키워'처럼 부정한 말은 근거로 삼지 않는다.
      final negated = await repo.readLifeType(const [
        LifeSource(LifeSourceKind.facilities, '강아지는 안 키워요'),
      ]);
      expect(negated.type, isNull);

      // 4) '다 주세요 인간'은 골고루 원한다고 직접 말했을 때만 고른다.
      final balanced = await repo.readLifeType(const [
        LifeSource(LifeSourceKind.note, '여러 시설을 골고루 챙기고 싶어요'),
      ]);
      expect(balanced.type, LifeType.balanced);

      // 5) '반려동물은 빼 줘'는 분류를 따로 뺄 수 없다고 솔직히 알린다.
      final controller = RecommendChatController(
        fakeRepositories(),
        guestSession(),
      );
      await controller.start();
      await controller.send('반려동물은 빼 줘');
      expect(
        controller.messages.last.text,
        '분류를 따로 뺄 수는 없어요. 다른 유형을 고를 수 있어요.',
      );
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
        const Weights(housing: 100, commute: 60, infrastructure: 40),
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

    test('예산을 낮추면 가상 동네의 맞는 비율도 실제 동네처럼 내려간다', () async {
      Future<Map<String, RecommendedRegion>> regions(int rentMaxWon) async {
        final result = await recommendation.recommend(
          RecommendRequest(
            destination: '용산역',
            commuteLimitMinutes: 60,
            depositMaxWon: 10000000,
            rentMaxWon: rentMaxWon,
          ),
          Weights.standard,
        );
        return {for (final region in result.ranked) region.name: region};
      }

      double housing(RecommendedRegion? region) =>
          region!.detail!.scores[ScoreKind.housing]!;
      final (usual, tight) = (await regions(700000), await regions(350000));
      for (final name in ['상도1동', '신길7동']) {
        expect(housing(tight[name]), lessThan(housing(usual[name])));
      }
      expect(housing(tight['상도1동']), lessThan(5));
      final names = tight.keys.toList();
      expect(names.indexOf('신길7동'), lessThan(names.indexOf('상도1동')));

      final gangnam = await recommendation.recommend(
        const RecommendRequest(
          destination: '강남역',
          commuteLimitMinutes: 40,
          depositMaxWon: 10000000,
          rentMaxWon: 700000,
        ),
        const Weights(housing: 45, commute: 35, infrastructure: 20),
      );
      expect(
        [for (final r in gangnam.ranked.take(3)) r.name],
        ['신길7동', '도곡1동', '남현동'],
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
      await chat.submitReview();
      final running = chat.confirmLifeTypeAndRecommend();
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

    test('한 번에 여러 조건을 말하면 모두 뽑아낸다', () async {
      final heard = await chat.interpret(
        '강남역으로 40분 안에 가고 싶고 1000에 60 정도 생각해',
        const TalkContext(asked: []),
      );
      expect(heard.values[AnswerKey.destination], '강남역');
      expect(heard.values[AnswerKey.commute], 40);
      expect(heard.values[AnswerKey.deposit], 10000000);
      expect(heard.values[AnswerKey.rent], 600000);
    });

    test('같은 말에서 금액을 고쳐 말하면 고친 값만 남긴다', () async {
      final heard = await chat.interpret(
        '월세 60, 아니 50으로 할게',
        const TalkContext(asked: [ChatQuestion.rent]),
      );
      expect(heard.values[AnswerKey.rent], 500000);
    });

    test('항목 이름 없는 숫자는 한 가지만 물었을 때만 넣고 두 가지면 다시 묻는다', () async {
      final single = await chat.interpret(
        '80 정도요',
        const TalkContext(
          question: ChatQuestion.expenses,
          asked: [ChatQuestion.expenses],
        ),
      );
      expect(single.values[AnswerKey.expenses], 800000);
      expect(single.ambiguousAnswer, isFalse);

      final bundled = await chat.interpret(
        '80 정도요',
        const TalkContext(
          question: ChatQuestion.income,
          asked: [ChatQuestion.income, ChatQuestion.expenses],
        ),
      );
      expect(bundled.values, isEmpty);
      expect(bundled.ambiguousAnswer, isTrue);
    });

    test('저축 안 함은 0원으로 적고, 모른다는 답과 구분한다', () async {
      final zero = await chat.interpret(
        '저축은 따로 안 해',
        const TalkContext(asked: [ChatQuestion.saving]),
      );
      expect(zero.values[AnswerKey.savingGoal], 0);

      final unknown = await chat.interpret(
        '잘 모르겠어요',
        const TalkContext(asked: [ChatQuestion.saving]),
      );
      expect(unknown.values[AnswerKey.savingGoal], isNull);
      expect(unknown.intent, ReplyIntent.skip);
    });

    test('모호한 수입 표현은 숫자로 바꾸지 않고 다시 묻는다', () async {
      final controller = RecommendChatController(
        fakeRepositories(),
        guestSession(),
      );
      await controller.start();
      await controller.send('강남역으로 40분 안에 출근해요');
      expect(controller.activeQuestions, contains(ChatQuestion.income));
      await controller.send('월급이 많지는 않아요');
      expect(controller.answers.finance[FinanceKey.income], isNull);
      expect(controller.activeQuestions, [ChatQuestion.income]);
      expect(controller.messages.last.text, contains('실수령액'));
    });

    test('우선순위 문장에서 순서(50/30/20)를 뽑고 점수에 없는 요소는 솔직히 알린다', () async {
      final controller = RecommendChatController(
        fakeRepositories(),
        guestSession(),
      );
      await controller.start();
      await controller.send('첫째는 역까지 걸어서 몇 분인지, 둘째는 편의점, 셋째는 월세야');
      expect(controller.answers.priorities, [
        ScoreKind.commute,
        ScoreKind.infrastructure,
        ScoreKind.housing,
      ]);
      expect(
        controller.answers.weights,
        const Weights(housing: 20, commute: 50, infrastructure: 30),
      );
      expect(
        controller.messages.any((m) => m.text.contains('점수에는 넣지 못해요')),
        isTrue,
      );
      expect(
        controller.messages.any((m) => m.text.contains('순위와 상관없이 빠져요')),
        isTrue,
      );
    });

    test('우선순위 부분 답변과 동률, 순서 맞바꾸기를 각각 처리한다', () async {
      // 1) '통근이 제일 중요해' → 남은 두 가지 순서를 이어 묻는다.
      final firstOnly = RecommendChatController(
        fakeRepositories(),
        guestSession(),
      );
      await firstOnly.start();
      for (final msg in talk.take(9)) {
        await firstOnly.send(msg);
      }
      expect(firstOnly.activeQuestions, [ChatQuestion.priority]);
      await firstOnly.send('통근이 제일 중요해');
      expect(firstOnly.answers.hasPriorities, isFalse);
      expect(firstOnly.messages.last.text, contains('남은'));
      await firstOnly.send('생활보다 주거비요');
      expect(firstOnly.answers.priorities, [
        ScoreKind.commute,
        ScoreKind.housing,
        ScoreKind.infrastructure,
      ]);

      // 2) '주거비는 상관없어' → 3순위로 두고 남은 두 가지 중 1순위를 묻는다.
      final lastOnly = RecommendChatController(
        fakeRepositories(),
        guestSession(),
      );
      await lastOnly.start();
      for (final msg in talk.take(9)) {
        await lastOnly.send(msg);
      }
      await lastOnly.send('주거비는 상관없어');
      expect(lastOnly.answers.hasPriorities, isFalse);
      expect(lastOnly.messages.last.text, contains('3순위'));
      await lastOnly.send('생활이 1순위야');
      expect(lastOnly.answers.priorities, [
        ScoreKind.infrastructure,
        ScoreKind.commute,
        ScoreKind.housing,
      ]);

      // 3) '둘 다 중요해' → 한 번 다시 묻고, 또 못 정하면 채운 뒤 확인 카드를 안내한다.
      final tied = RecommendChatController(fakeRepositories(), guestSession());
      await tied.start();
      for (final msg in talk.take(9)) {
        await tied.send(msg);
      }
      await tied.send('둘 다 중요해');
      expect(tied.answers.hasPriorities, isFalse);
      await tied.send('다 똑같아');
      expect(tied.answers.hasPriorities, isTrue);
      expect(
        tied.messages.any((m) => m.text.contains('확인 카드에서 순서를 바꿀 수 있어요')),
        isTrue,
      );

      // 4) '통근이랑 주거 순서 바꿔 줘' → 두 항목의 순서를 맞바꾼다.
      await firstOnly.send('통근이랑 주거 순서 바꿔 줘');
      expect(firstOnly.answers.priorities, [
        ScoreKind.housing,
        ScoreKind.commute,
        ScoreKind.infrastructure,
      ]);
      expect(
        firstOnly.answers.weights,
        const Weights(housing: 50, commute: 30, infrastructure: 20),
      );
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

    test('시세보다 적으면 방향을 고르게 하고, 저렴한 동네를 고르면 주거비 1순위를 확인한다', () async {
      final chat = await upToRent('실수령액 180만 원이요');
      expect(chat.plan.level, RentLevel.short);
      expect(chat.examples.first, '저렴한 동네 위주로 볼게요');
      await chat.send(chat.examples.first);
      expect(chat.answers.rentWon, 500000);
      expect(chat.activeQuestions, [ChatQuestion.priority]);
      expect(chat.messages.last.text, contains('주거비를 1순위로 미리 두었어요'));
      await chat.send('통근 다음 생활이요');
      expect(chat.answers.priorities.first, ScoreKind.housing);
      expect(chat.answers.weights.housing, 50);
      await chat.send('편의점과 카페요');
      expect(chat.questionsDone, isTrue);
    });

    test('수입을 미루면 낼 수 있는 월세를 계산하지 않고, 적을 때까지 추천하지 않는다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await chat.start();
      // 첫 번째 거절에는 이유를 설명하며 한 번 더 묻고, 두 번째 거절에는 확인 카드로 미룬다.
      await chat.send('생활비 80만 원이고 매달 50만 원 저축해요');
      await chat.send('말하고 싶지 않아요');
      expect(chat.activeQuestions, [ChatQuestion.income]);
      await chat.send('말하고 싶지 않아요');
      for (final answer in talk.skip(3)) {
        await chat.send(answer);
      }
      expect(chat.plan.level, RentLevel.unknown);
      expect(chat.plan.maxRentWon, isNull);
      expect(chat.answers.rentWon, 600000);
      expect(chat.reviewProblem, ReviewProblem.income);
      await chat.submitReview();
      expect(chat.phase, RecommendPhase.idle);
      chat.setFinance(chat.answers.finance.withValue(FinanceKey.income, 0));
      expect(chat.reviewProblem, isNull);
    });

    test('희망 통근 안에 거래가 적으면 서울 전체와 견주지 않고 낼 수 있는 월세만 말한다', () async {
      final chat = RecommendChatController(fakeRepositories(), guestSession());
      await chat.start();
      for (final answer in talk.take(5)) {
        await chat.send(answer);
      }
      await chat.send('5분까지요');
      await chat.send('원룸이나 오피스텔이요');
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
      for (final answer in talk.take(4)) {
        await chat.send(answer);
      }
      await chat.send('통근은 40분까지요');
      await chat.send('아직 정해지지 않았어요');
      await chat.send('아직 정해지지 않았어요');
      await chat.send('원룸이나 오피스텔이고 크기는 상관없어요');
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
