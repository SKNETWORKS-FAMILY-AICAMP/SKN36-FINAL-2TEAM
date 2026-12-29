import 'dart:async';

import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/data/models/life_type.dart';
import 'package:escapehome/data/models/recommendation.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:escapehome/screens/ui_041_chat/recommend_chat_controller.dart';
import 'package:escapehome/screens/ui_041_chat/region_card.dart';
import 'package:escapehome/screens/ui_041_chat/region_reason.dart';
import 'package:escapehome/screens/ui_041_chat/review_card.dart';
import 'package:escapehome/widgets/seoul_map/seoul_map_view.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'helpers.dart';

void main() {
  for (final (name, size) in [('웹', webSize), ('모바일', mobileSize)]) {
    testWidgets('$name 폭: 랜딩에서 추천 결과 3곳까지 눌러서 간다', (tester) async {
      await pumpApp(tester, size: size);
      await tapVisible(tester, find.text('시작하기'));
      await tapVisible(tester, find.text('나에게 맞는 동네 찾기'));

      for (final answer in [
        '250만 원 정도예요',
        '80만 원 정도요',
        '매달 50만 원이요',
        '1,000만 원이요',
        '원룸이나 오피스텔이요',
        '강남역이요',
        '40분까지요',
        '크기는 상관없어요',
        '70만 원이면 좋겠어요',
        '헬스장이랑 마트요',
        '출퇴근이 편한 거요',
      ]) {
        await tapVisible(tester, findKo(answer).last);
      }

      // 버튼을 누르기 전에는 추천하지 않는다.
      expect(findKo('이렇게 이해했어요'), findsOneWidget);
      expect(find.byType(RegionCard), findsNothing);
      await tapVisible(tester, find.text('이 조건으로 동네 찾기'));

      final names = tester
          .widgetList<RegionCard>(find.byType(RegionCard))
          .map((card) => card.region.name);
      expect(names, ['도곡1동', '남현동', '신길7동']);
      expect(chatOf(tester).answers.field(ConditionKey.rent).confirmed, isTrue);
    });
  }

  testWidgets('비회원에게는 이름, 순위, 종합 점수만 보인다', (tester) async {
    await openReview(tester);
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(chatOf(tester).result!.ranked.every((r) => r.detail == null), true);
    expect(find.byType(ScoreBars), findsNothing);
    expect(findKo('대표 월세'), findsNothing);
    expect(findKo('희망 통근 40분 안에 드는 동네만'), findsOneWidget);
    expect(find.text('뺀 동 보기'), findsNothing);
    expect(find.text('내 조건 안에서만 보기'), findsNothing);
  });

  testWidgets('상세 보기로 가입하면 같은 조건으로 다시 계산해 마이페이지로 간다', (tester) async {
    await openReview(tester);
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    await tapVisible(tester, find.text('회원가입하고 상세 보기').first);
    expect(findKo('동네 상세는 회원만 볼 수 있어요'), findsOneWidget);

    await signIn(tester);
    final chat = chatOf(tester);
    expect(chat.isMember, isTrue);
    expect(chat.result!.ranked.first.detail, isNotNull);
    expect(find.byType(RegionCard), findsNothing);
  });

  testWidgets('회원은 점수, 통근, 뺀 동을 볼 수 있다', (tester) async {
    await _memberResults(tester);
    expect(find.byType(ScoreBars), findsNWidgets(3));
    expect(findKo('대표 월세'), findsNWidgets(3));

    await tapVisible(tester, find.text('뺀 동 보기'));
    expect(findKo('다른 동네는 왜 빠졌나요?'), findsOneWidget);
    expect(findKo('분 길어요'), findsWidgets);
    await tester.tapAt(const Offset(5, 5));
    await tester.pumpAndSettle();

    await tapVisible(tester, find.text('확인 어려운 동 보기'));
    expect(findKo('통근시간 확인이 어려운 동'), findsOneWidget);
  });

  testWidgets('통근이 더 짧은 동과 지도에서 누른 동의 이유를 알려 준다', (tester) async {
    await _memberResults(tester);
    final chat = chatOf(tester);
    final shown = chat.visibleRegions;
    double minutes(RecommendedRegion region) =>
        region.detail!.commute.averageMinutes!;
    final longest = shown.map(minutes).reduce((a, b) => a > b ? a : b);
    expect(chat.shorterRegions, isNotEmpty);
    for (final (rank, region) in chat.shorterRegions) {
      expect(rank, greaterThan(3));
      expect(minutes(region), lessThan(longest));
      expect(regionReason(chat, region), isNot(contains('안전')));
    }

    await tapVisible(tester, find.text('뺀 동 보기'));
    final mapTab = tester.getCenter(find.text('지도'));
    await tapVisible(
      tester,
      find.text('통근이 더 짧은 동 ${chat.shorterRegions.length}곳'),
    );
    expect(findKo('순위가 내려갔어요'), findsWidgets);
    // 어느 동네와 견줬는지 밝히고, 내용이 짧아져도 버튼 자리는 그대로다.
    expect(findKo('3위 ${shown.last.name}과 견주면'), findsWidgets);
    expect(tester.getCenter(find.text('지도')).dy, mapTab.dy);

    await tapVisible(tester, find.text('지도'));
    final view = tester.widget<SeoulMapView>(find.byType(SeoulMapView));
    void press(RecommendedRegion region) =>
        view.onDong!(view.content.map.indexOf(region.district, region.name));
    press(chat.excludedRegions.first);
    await tester.pumpAndSettle();
    expect(findKo('더 걸려서 순위에 넣지 않았어요'), findsOneWidget);
    expect(find.text('순위 밖'), findsOneWidget);
    press(shown.first);
    await tester.pumpAndSettle();
    expect(findKo('지금 추천한 동네예요'), findsOneWidget);
    press(chat.unverifiedRegions.first);
    await tester.pumpAndSettle();
    expect(findKo('통근시간을 확인하지 못했어요'), findsOneWidget);
  });

  for (final width in [320.0, 360.0, 390.0, 768.0]) {
    testWidgets('폭 ${width.round()}: 다른 동네 창이 넘치지 않는다', (tester) async {
      final chat = await _memberResults(tester);
      tester.view.physicalSize = Size(width, 844);
      await tester.pumpAndSettle();
      await tapVisible(tester, find.text('뺀 동 보기'));
      await tapVisible(
        tester,
        find.text('통근이 더 짧은 동 ${chat.shorterRegions.length}곳'),
      );
      await tapVisible(tester, find.text('지도'));
      final view = tester.widget<SeoulMapView>(find.byType(SeoulMapView));
      final (_, region) = chat.shorterRegions.first;
      view.onDong!(view.content.map.indexOf(region.district, region.name));
      await tester.pumpAndSettle();
      expect(find.byType(RegionReason), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('조건을 옮기지 않고 로그인해도 보고 있는 결과로 보고서를 연다', (tester) async {
    final chat = await openReview(tester);
    await settle(tester, chat.submitReview());
    await tapVisible(tester, find.text('종합 분석 보고서 만들기'));
    await tapVisible(tester, find.text('이미 가입한 회원으로 체험하기').hitTestable());
    await tapVisible(tester, find.text('지금은 옮기지 않기'));
    expect(find.text('PDF 저장 · 출력'), findsOneWidget);
    expect(findKo('계정에 옮기지 않은 추천이라'), findsOneWidget);
  });

  testWidgets('결과를 본 뒤 고치면 같은 카드로 돌아가고 순위 변화를 알려 준다', (tester) async {
    final chat = await _memberResults(tester);
    await tapVisible(tester, find.text('조건·비중 바꾸기'));
    expect(find.byType(ReviewCard), findsOneWidget);
    expect(find.byType(RegionCard), findsNothing);
    expect(findKo('아직 바꾼 조건이 없어요'), findsOneWidget);

    chat.setWeight(ScoreKind.housing, 90);
    await tester.pumpAndSettle();
    expect(findKo('바꾼 것 · 비중'), findsOneWidget);
    await tapVisible(tester, find.text('다시 추천받기').last);
    expect(find.byType(RegionCard), findsNWidgets(3));
    expect(
      findKo('서울 전체 순위').evaluate().length +
          findKo('지난 결과와 순위가 같아요').evaluate().length,
      3,
    );
  });

  testWidgets('바꾸지 않고 결과 보기를 누르면 고친 값을 버린다', (tester) async {
    final chat = await _memberResults(tester);
    await tapVisible(tester, find.text('조건·비중 바꾸기'));
    chat.setCondition(ConditionKey.commute, 60);
    await tester.pumpAndSettle();
    await tapVisible(tester, find.text('바꾸지 않고 결과 보기').last);
    expect(chat.answers.commuteMinutes, 40);
    expect(find.byType(RegionCard), findsNWidgets(3));
  });

  testWidgets('관심 동네를 고르면 그 안의 순위가 먼저 나온다', (tester) async {
    final chat = await openReview(tester);
    chat.setCondition(ConditionKey.area, ['관악구']);
    await tester.pumpAndSettle();
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    final first = tester.widget<RegionCard>(find.byType(RegionCard).first);
    expect(first.region.district, '관악구');
    expect(find.text('고른 지역 1위'), findsOneWidget);

    await tapVisible(tester, find.text('서울 전체에서'));
    expect(find.text('고른 지역 1위'), findsNothing);
    expect(find.byType(RegionCard), findsNWidgets(3));
  });

  testWidgets('출근지나 통근시간이 없으면 추천하지 않고 알려 준다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    final chat = chatOf(tester);
    while (!chat.questionsDone) {
      await settle(tester, chat.skipQuestion());
    }
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(findKo('출근하는 곳을 골라 주세요'), findsWidgets);
    expect(chat.phase, RecommendPhase.idle);
  });

  testWidgets('수입은 미뤄도 확인 카드에서 꼭 적게 한다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    final chat = chatOf(tester);
    await tapVisible(tester, find.text('나중에 적을게요'));
    expect(findKo('한 달 실수령액은 추천받을 때 꼭 필요해요'), findsWidgets);
    // 생활비는 모른다고 할 수 있다.
    expect(find.text('잘 모르겠어요'), findsOneWidget);
    for (final answer in talk.skip(1)) {
      await settle(tester, chat.send(answer));
    }
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(findKo('한 달 실수령액을 적어 주세요'), findsWidgets);
    // 위로 올라간 자리에서도 어느 칸이 비었는지 보인다.
    expect(find.text('꼭 필요해요. 금액을 적어 주세요.'), findsOneWidget);
    expect(chat.phase, RecommendPhase.idle);
  });

  testWidgets('이전 질문으로 돌아가 답을 바꾸면 묻던 곳에서 이어 간다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    final chat = chatOf(tester);
    for (final answer in talk.take(5)) {
      await settle(tester, chat.send(answer));
    }
    expect(chat.question, ChatQuestion.place);
    await tapVisible(tester, find.text('이전 질문'));
    expect(chat.question, ChatQuestion.housing);
    expect(find.text('그대로 둘게요'), findsOneWidget);
    await tapVisible(tester, findKo('빌라를 찾고 있어요').last);
    expect(chat.answers.housing, ['빌라']);
    expect(chat.question, ChatQuestion.place);
  });

  testWidgets('앞의 답을 말로 바꿀 수 있다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    final chat = chatOf(tester);
    for (final answer in talk.take(6)) {
      await settle(tester, chat.send(answer));
    }
    await settle(tester, chat.send('보증금 500만 원으로 바꿀게요'));
    expect(chat.answers.depositWon, 5000000);
    expect(chat.question, ChatQuestion.commute);
  });

  testWidgets('생활유형은 사용자가 정한 뒤에만 비중에 반영한다', (tester) async {
    final chat = await openReview(tester);
    expect(chat.answers.lifeType, isNull);
    await tapVisible(tester, find.text('자세히 보고 고르기'));
    await tapVisible(tester, find.text('유형 10종'));
    await tapVisible(tester, findKo(LifeType.pet.label).last);
    expect(chat.answers.lifeType, isNull);
    await tapVisible(tester, find.text('이 유형으로 결정'));
    expect(chat.answers.lifeType, LifeType.pet);
    for (final group in LifeType.pet.groups) {
      expect(chat.answers.lifeLevelOf(group), LifeLevel.high);
    }
    expect(find.text('내가 확인함'), findsOneWidget);
  });

  testWidgets('다른 챗봇이 맡는 이야기는 확인한 정보만 옮긴다', (tester) async {
    final chat = await openReview(tester);
    await settle(tester, chat.send('계약서를 확인하고 싶어요'));
    await tapVisible(tester, find.text('도우미 챗봇으로 옮기기'));
    expect(findKo('도우미 챗봇으로 옮길까요'), findsOneWidget);
    // 아직 추천받기를 누르지 않아 확인한 조건이 없다.
    expect(findKo('가져갈 확인된 정보가 없어요'), findsOneWidget);
    await tapVisible(tester, find.text('옮기기'));
    expect(find.byType(ReviewCard), findsNothing);
  });

  testWidgets('정책 버튼은 누른 동네를 들고 도우미 챗봇으로 간다', (tester) async {
    await openReview(tester);
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    final region = tester
        .widget<RegionCard>(find.byType(RegionCard).first)
        .region;
    await tapVisible(tester, findKo('도우미 챗봇에서 정책 알아보기').first);
    expect(
      findKo('${region.name} (${region.district}) 기준으로 봐요'),
      findsOneWidget,
    );
  });

  testWidgets('챗봇이 답하지 못하면 직접 입력 카드로 끝까지 간다', (tester) async {
    await pumpApp(
      tester,
      location: '/chat/recommend',
      repositories: fakeRepositories(chat: _BrokenChat()),
    );
    await tapVisible(tester, findKo('250만 원 정도예요'));
    expect(findKo('지금은 AI가 답하지 못했어요'), findsOneWidget);
    await tester.enterText(find.byType(TextField).first, '250');
    await tester.pumpAndSettle();
    await tapVisible(tester, find.text('이 내용으로 계속하기'));
    expect(chatOf(tester).question, ChatQuestion.expenses);
    expect(chatOf(tester).answers.finance.values.values, contains(2500000));
  });

  testWidgets('추천이 실패하면 다시 시도할 수 있다', (tester) async {
    final flaky = _FlakyRecommendation();
    await openReview(
      tester,
      repositories: fakeRepositories(recommendation: flaky),
    );
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(chatOf(tester).phase, RecommendPhase.failed);
    flaky.broken = false;
    await tapVisible(tester, find.text('다시 시도하기'));
    expect(find.byType(RegionCard), findsNWidgets(3));
  });

  testWidgets('처음부터 다시 하기는 먼저 묻는다', (tester) async {
    final chat = await openReview(tester);
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    await tapVisible(tester, find.text('처음부터 다시 하기'));
    expect(findKo('처음부터 다시 할까요?'), findsOneWidget);
    await tapVisible(tester, find.text('지우고 처음부터'));
    expect(chat.step, 0);
    expect(chat.answers.hasAnyCondition, isFalse);
  });

  testWidgets('전화번호는 대화에 남기지 않는다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    final before = chatOf(tester).messages.length;
    await tester.enterText(find.byType(TextField).first, '010-0000-0000이에요');
    await tester.tap(find.text('보내기'));
    await tester.pumpAndSettle();
    expect(chatOf(tester).messages.length, before);
    expect(findKo('개인정보는 대화에 남기지 않았어요'), findsOneWidget);
  });

  testWidgets('회원은 지난 추천의 조건을 불러와 확인 카드에서 본다', (tester) async {
    await pumpApp(tester, location: '/chat/recommend');
    await tapVisible(tester, find.text('로그인'));
    await signIn(tester, asNewcomer: false);
    final chat = chatOf(tester);
    expect(chat.recentsInOrder, isNotEmpty);
    await tapVisible(tester, find.text('지난 조건 불러오기').first);
    chat.reuse(chat.recentsInOrder.first);
    await tester.pumpAndSettle();
    expect(chat.questionsDone, isTrue);
    expect(chat.isReviewing, isTrue);
    expect(chat.answers.destination, isNotNull);
  });

  testWidgets('가짜 결과에는 세 동만 실제 자료라는 안내가 남는다', (tester) async {
    await openReview(tester);
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(findKo('도곡1동·남현동·신길7동만 실제 자료예요'), findsOneWidget);
    expect(findKo('시험용 자료로 계산한 결과예요.'), findsNothing);
  });

  testWidgets('시험용 서버 결과에는 시험용 안내만 보인다', (tester) async {
    await openReview(
      tester,
      repositories: fakeRepositories(recommendation: _FixtureRecommendation()),
    );
    await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
    expect(findKo('시험용 자료로 계산한 결과예요.'), findsOneWidget);
    expect(findKo('도곡1동·남현동·신길7동만 실제 자료예요'), findsNothing);
  });

  testWidgets('가짜 추천은 계산 단계를 보여 준다', (tester) async {
    final held = _HeldRecommendation(reportsStages: true);
    await openReview(
      tester,
      repositories: fakeRepositories(recommendation: held),
    );
    await tester.ensureVisible(find.text('이 조건으로 동네 찾기'));
    await tester.tap(find.text('이 조건으로 동네 찾기'));
    await tester.pump();
    expect(find.text('동네 자료 불러오기'), findsOneWidget);
    expect(find.text('조건에 맞는 동네를 찾고 있어요'), findsNothing);
    held.done.complete(_sampleResult());
    await tester.pumpAndSettle();
  });

  testWidgets('서버 추천은 단계 체크 없이 찾는 중만 보여 준다', (tester) async {
    final held = _HeldRecommendation(reportsStages: false);
    await openReview(
      tester,
      repositories: fakeRepositories(recommendation: held),
    );
    await tester.ensureVisible(find.text('이 조건으로 동네 찾기'));
    await tester.tap(find.text('이 조건으로 동네 찾기'));
    await tester.pump();
    expect(findKo('조건에 맞는 동네를 찾고 있어요'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsWidgets);
    expect(find.text('동네 자료 불러오기'), findsNothing);
    expect(find.byIcon(Icons.check_circle), findsNothing);
    held.done.complete(_sampleResult(fixture: true));
    await tester.pumpAndSettle();
  });
}

Future<RecommendChatController> _memberResults(WidgetTester tester) async {
  final chat = await openReview(tester);
  await tapVisible(tester, find.text('로그인'));
  await signIn(tester);
  await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
  return chat;
}

class _BrokenChat implements ChatRepository {
  final _ok = fakeRepositories().chat;

  @override
  Future<ChatReply> interpret(String text, TalkContext context) async =>
      throw const DataException('fail');

  @override
  Future<LifeReading> readLifeType(List<LifeSource> sources) =>
      _ok.readLifeType(sources);

  @override
  Future<WeightSuggestion> suggestWeights(String? priority) =>
      _ok.suggestWeights(priority);
}

class _FlakyRecommendation implements RecommendationRepository {
  final _ok = fakeRepositories().recommendation;
  bool broken = true;

  @override
  bool get reportsStages => true;

  @override
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  }) async {
    if (broken) throw const DataException('요청을 처리하지 못했어요.');
    return _ok.recommend(request, weights, onStage: onStage);
  }
}

RecommendationResult _sampleResult({bool fixture = false}) =>
    RecommendationResult(
      id: 'sample',
      ranked: const [
        RecommendedRegion(
          itemId: '1162054500',
          admCode: '1162054500',
          district: '관악구',
          name: '청림동',
          overallRank: 2,
          totalScore: 72.6,
        ),
      ],
      excluded: const [],
      unverified: const [],
      usesFixtureData: fixture,
    );

class _FixtureRecommendation implements RecommendationRepository {
  @override
  bool get reportsStages => false;

  @override
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  }) async => _sampleResult(fixture: true);
}

class _HeldRecommendation implements RecommendationRepository {
  _HeldRecommendation({required this.reportsStages});

  @override
  final bool reportsStages;
  final done = Completer<RecommendationResult>();

  @override
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  }) {
    if (reportsStages) onStage?.call(RecommendStage.loadRegions);
    return done.future;
  }
}
