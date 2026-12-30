import 'package:escapehome/app/app.dart';
import 'package:escapehome/app/app_scope.dart';
import 'package:escapehome/data/fake/fake_assistant_data.dart';
import 'package:escapehome/data/fake/fake_auth_repository.dart';
import 'package:escapehome/data/fake/fake_chat_repository.dart';
import 'package:escapehome/data/fake/fake_legal_repository.dart';
import 'package:escapehome/data/fake/fake_map_repository.dart';
import 'package:escapehome/data/fake/fake_member_repositories.dart';
import 'package:escapehome/data/fake/fake_notice_repository.dart';
import 'package:escapehome/data/fake/fake_place_repository.dart';
import 'package:escapehome/data/fake/fake_plan_repository.dart';
import 'package:escapehome/data/fake/fake_policy_repository.dart';
import 'package:escapehome/data/fake/fake_recommendation_repository.dart';
import 'package:escapehome/data/fake/fake_record_repository.dart';
import 'package:escapehome/data/guest_session.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:escapehome/platform/guest_storage.dart';
import 'package:escapehome/screens/ui_041_chat/recommend_chat_controller.dart';
import 'package:escapehome/widgets/ko_text.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

const webSize = Size(1440, 1000);
const mobileSize = Size(390, 844);

/// 기다리는 시간이 없는 가짜 한 벌. 필요한 것만 갈아 끼운다.
AppRepositories fakeRepositories({
  ChatRepository? chat,
  PlanRepository? plan,
  RecommendationRepository? recommendation,
  ProfileRepository? profile,
}) {
  final auth = FakeAuthRepository();
  final assistant = FakeAssistantData();
  return AppRepositories(
    auth: auth,
    chat: chat ?? const FakeChatRepository(delay: Duration.zero),
    contract: FakeContractRepository(assistant, delay: Duration.zero),
    legal: FakeLegalRepository(assistant),
    map: FakeMapRepository(),
    notices: FakeNoticeRepository(auth),
    places: const FakePlaceRepository(),
    plan: plan ?? FakePlanRepository(),
    policies: FakePolicyRepository(assistant),
    profile: profile ?? FakeProfileRepository(),
    recommendation:
        recommendation ??
        FakeRecommendationRepository(
          isMember: () => auth.member != null,
          stageDelay: Duration.zero,
        ),
    records: FakeRecordRepository(auth),
    visits: FakeVisitRepository(auth),
  );
}

/// 질문 11개의 답. 차례는 [ChatQuestion]과 같다.
const talk = [
  '실수령액 250만 원 정도예요',
  '생활비 80만 원 정도요',
  '매달 50만 원 저축해요',
  '보증금 1,000만 원이요',
  '강남역이요',
  '40분까지요',
  '원룸이나 오피스텔이요',
  '크기는 상관없어요',
  '60만 원이요',
  '통근, 주거비, 생활 순서로 중요해요',
  '헬스장이랑 마트요',
];

/// 화면 없이 확인 카드까지 간다.
Future<void> talkThrough(RecommendChatController chat) async {
  await chat.start();
  for (final answer in talk) {
    await chat.send(answer);
  }
}

/// 기기 저장소 대신 쓰는 메모리. [text]가 기기에 남은 값이다.
class MemoryStorage implements GuestStorage {
  MemoryStorage({this.isAvailable = true});

  @override
  final bool isAvailable;
  String? text;
  bool full = false;

  @override
  Future<String?> read() async => text;

  @override
  Future<void> write(String value) async {
    if (full) throw StateError('저장 공간 부족');
    text = value;
  }

  @override
  Future<void> delete() async => text = null;
}

/// 따로 주지 않으면 보관할 수 없는 기기로 본다.
GuestSession guestSession({
  MemoryStorage? storage,
  DateTime Function() now = DateTime.now,
}) => GuestSession(storage ?? MemoryStorage(isAvailable: false), now: now);

Future<void> pumpApp(
  WidgetTester tester, {
  Size size = webSize,
  String location = '/',
  AppRepositories? repositories,
  GuestSession? guest,
  bool? isStill,
  Duration minThinking = Duration.zero,
}) async {
  // 랜딩은 쉬지 않고 움직여서, 따로 말하지 않으면 '동작 줄이기'를 켜고 본다.
  tester.platformDispatcher.accessibilityFeaturesTestValue =
      FakeAccessibilityFeatures(disableAnimations: isStill ?? location == '/');
  addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
  final session = guest ?? guestSession();
  await session.open();
  tester.view
    ..physicalSize = size
    ..devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    EscapeHomeApp(
      // 새로고침처럼 앱을 처음부터 다시 만든다.
      key: UniqueKey(),
      guestSession: session,
      repositories: repositories ?? fakeRepositories(),
      initialLocation: location,
      minThinking: minThinking,
    ),
  );
  // 움직이는 랜딩은 멈추지 않으므로 기다리는 것은 부른 쪽이 정한다.
  if (location == '/' && isStill == false) return tester.pump();
  await tester.pumpAndSettle();
}

RecommendChatController chatOf(WidgetTester tester) =>
    tester.widget<AppScope>(find.byType(AppScope)).recommendChat;

/// 테스트 안에서는 시간이 저절로 흐르지 않으므로, 화면을 돌린 뒤에 결과를 기다린다.
Future<void> settle(WidgetTester tester, Future<void> work) async {
  await tester.pumpAndSettle();
  await work;
  await tester.pumpAndSettle();
}

/// [KoText]는 보이지 않는 문자를 넣으므로 원래 문장으로 찾는다.
Finder findKo(String text) => find.byWidgetPredicate(
  (widget) => widget is KoText && widget.data.contains(text),
  description: 'KoText "$text"',
);

Future<void> tapVisible(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pumpAndSettle();
  await tester.tap(finder);
  await tester.pumpAndSettle();
}

/// 확인 카드를 확인하고 제안된 생활유형까지 확인해 추천 결과 화면까지 간다.
Future<void> confirmReviewAndLifeType(WidgetTester tester) async {
  await tapVisible(tester, find.text('이 조건으로 동네 찾기'));
  final confirmType = find.text('이 유형으로 추천받기');
  if (confirmType.evaluate().isNotEmpty) {
    await tapVisible(tester, confirmType);
  }
}

/// 추천 챗봇을 열고 질문에 모두 답해 확인 카드까지 간다.
Future<RecommendChatController> openReview(
  WidgetTester tester, {
  Size size = webSize,
  AppRepositories? repositories,
}) async {
  await pumpApp(
    tester,
    size: size,
    location: '/chat/recommend',
    repositories: repositories,
  );
  final chat = chatOf(tester);
  for (final answer in talk) {
    await settle(tester, chat.send(answer));
  }
  return chat;
}

/// 열려 있는 로그인 창을 끝까지 눌러 회원이 된다. 지금 조건도 함께 옮긴다.
Future<void> signIn(WidgetTester tester, {bool asNewcomer = true}) async {
  final other = find.text(asNewcomer ? '처음 가입하는 화면 체험하기' : '이미 가입한 회원으로 체험하기');
  await tapVisible(
    tester,
    other.evaluate().isEmpty ? find.text('카카오로 시작하기') : other,
  );
  if (asNewcomer) {
    for (final box in [0, 1]) {
      await tapVisible(tester, find.byType(CheckboxListTile).at(box));
    }
    await tapVisible(tester, find.text('동의하고 가입 끝내기'));
  }
  final keep = find.text('동의하고 옮기기');
  if (keep.evaluate().isNotEmpty) await tapVisible(tester, keep);
}
