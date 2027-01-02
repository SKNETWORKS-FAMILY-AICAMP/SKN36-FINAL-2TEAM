import 'models/answers.dart';
import 'models/conditions.dart';
import 'models/contract.dart';
import 'models/finance.dart';
import 'models/legal.dart';
import 'models/life_type.dart';
import 'models/member.dart';
import 'models/notice.dart';
import 'models/policy.dart';
import 'models/recommendation.dart';
import 'models/seoul_map.dart';
import 'models/visit.dart';

/// 화면은 이 파일의 repository만 부른다.
/// 가짜 데이터와 실제 API는 `main.dart`에서 갈아 끼운다.
class AppRepositories {
  const AppRepositories({
    this.budgetLab,
    this.memberWorkflow,
    required this.auth,
    required this.chat,
    required this.contract,
    required this.legal,
    required this.map,
    required this.notices,
    required this.places,
    required this.plan,
    required this.policies,
    required this.profile,
    required this.recommendation,
    required this.records,
    required this.visits,
  });

  final AuthRepository auth;
  final BudgetLabRepository? budgetLab;
  final MemberWorkflowRepository? memberWorkflow;
  final ChatRepository chat;
  final ContractRepository contract;
  final LegalRepository legal;
  final MapRepository map;
  final NoticeRepository notices;
  final PlaceRepository places;
  final PlanRepository plan;
  final PolicyRepository policies;
  final ProfileRepository profile;
  final RecommendationRepository recommendation;
  final RecordRepository records;
  final VisitRepository visits;
}

typedef MemberData = Map<String, dynamic>;

/// 회원의 단계와 권한은 서버가 결정한다. 비회원 저장소와 분리한다.
abstract interface class MemberWorkflowRepository {
  bool get lab;
  Future<MemberData> start();
  Future<MemberData> refresh();
  Future<MemberData> message(String text);
  Future<void> confirmFinance(MemberData values);
  Future<void> confirmHome(MemberData housing, MemberData location);
  Future<MemberData> action(String name, [MemberData fields = const {}]);
  Future<void> revision(bool allowOverrun);
  Future<MemberData> results();
  void clear();
}

/// 개발 모드에서만 연결한다. 후보값은 메모리에만 두고, 확정 후에만 계산한다.
abstract interface class BudgetLabRepository {
  Future<BudgetTurn> send(
    String text,
    Map<String, int> values, {
    bool confirm = false,
  });
}

class BudgetTurn {
  const BudgetTurn(
    this.message,
    this.values,
    this.summary,
    this.canConfirm,
    this.result,
  );
  final String message;
  final Map<String, int> values;
  final List<String> summary;
  final bool canConfirm;
  final ({int rent, int raw, int? deposit})? result;
}

/// 서버나 네트워크에서 난 문제. [message]는 사용자에게 그대로 보여 줄 수 있는 말이다.
class DataException implements Exception {
  const DataException(this.message, {this.code});
  final String message;
  final String? code;

  @override
  String toString() => 'DataException($code): $message';
}

/// 서버 응답의 형식이 약속과 다를 때 쓰는 말.
const unreadableResponseMessage = '응답을 읽지 못했어요. 잠시 뒤 다시 시도해 주세요.';

abstract interface class AuthRepository {
  Member? get member;

  /// 카카오 로그인 화면을 다녀온다. 처음 온 사람이면 [KakaoVisit.newcomer]를 주고
  /// [completeSignUp]을 부를 때까지 로그인하지 않는다.
  ///
  /// 처음 온 사람인지는 서버가 안다. [asNewcomer]는 두 경우를 체험하려고 둔 값이라
  /// 실제 로그인을 연결하면 없앤다.
  Future<KakaoVisit> visitKakao({required bool asNewcomer});
  Future<void> completeSignUp();
  Future<void> signOut();

  /// 탈퇴한다. 저장한 내용이 모두 지워지고 되돌릴 수 없다.
  Future<void> leave();
}

/// 추천 챗봇이 챙기는 항목과 단계(돈 이야기 → 집 이야기 → 우선순위 → 생활 이야기).
/// 단계는 다음에 무엇을 물을지 정할 때만 쓰고, 먼저 말한 값은 그대로 받아 둔다.
enum ChatQuestion {
  income('돈 이야기', [AnswerKey.income]),
  expenses('돈 이야기', [AnswerKey.expenses]),
  saving('돈 이야기', [AnswerKey.savingGoal]),
  deposit('돈 이야기', [AnswerKey.deposit]),
  place('집 이야기', [AnswerKey.destination]),
  commute('집 이야기', [AnswerKey.commute]),
  housing('집 이야기', [AnswerKey.housing]),
  size('집 이야기', [AnswerKey.size]),
  rent('집 이야기', [AnswerKey.rent]),
  priority('우선순위', []),
  facilities('생활 이야기', [AnswerKey.facilities]);

  const ChatQuestion(this.part, this.keys);

  /// 진행 표시에 보여 주는 묶음 이름.
  final String part;

  /// 이 질문으로 채우는 칸. 비어 있으면 우선순위 순서를 묻는다.
  final List<AnswerKey> keys;
}

/// 대화에서 뽑는 값의 이름.
///
/// 값의 형식: 금액은 int(원), destination은 String, commute는 int(분),
/// size는 [SizeRange], housing과 facilities는 `List<String>`.
enum AnswerKey {
  income('한 달 실수령액', finance: FinanceKey.income),
  expenses('독립 후 한 달 생활비', finance: FinanceKey.expenses),
  savingGoal('매달 저축할 돈', finance: FinanceKey.savingGoal),
  size('집 크기'),
  destination('출근하는 곳', condition: ConditionKey.destination),
  commute('희망 통근시간', condition: ConditionKey.commute),
  deposit('보증금', condition: ConditionKey.deposit),
  rent('월세', condition: ConditionKey.rent),
  housing('집 종류', condition: ConditionKey.housing),
  facilities('필요한 시설', condition: ConditionKey.facilities);

  const AnswerKey(this.label, {this.finance, this.condition});
  final String label;

  /// 예산 칸이면 그 이름.
  final FinanceKey? finance;

  /// 조건 칸이면 그 이름.
  final ConditionKey? condition;
}

/// 말을 알아들을 때 함께 알려 주는 대화의 상태.
class TalkContext {
  const TalkContext({
    this.question,
    this.asked = const [],
    this.askingAgain = false,
    this.rentLevel,
  });

  /// 지금 대표로 묻는 질문. 질문이 끝났으면 null이다.
  final ChatQuestion? question;

  /// 지금 한 번에 묶어 물은 질문들(최대 두 가지).
  /// 두 가지를 함께 물었는데 단위 없는 숫자만 답하면 어느 쪽인지 다시 묻는 데 쓴다.
  final List<ChatQuestion> asked;

  /// 이전 질문으로 돌아와 다시 묻는 중인지.
  final bool askingAgain;

  /// 월세를 정하는 차례에 예산이 어떤지.
  final RentLevel? rentLevel;

  List<ChatQuestion> get activeQuestions =>
      asked.isNotEmpty ? asked : [?question];
}

enum ReplyIntent {
  answer,

  /// 모르거나 말하고 싶지 않다.
  skip,
  declined,

  /// 다시 묻는 중에 "그대로 둘게요"라고 했다.
  keep,

  /// 바로 앞 질문으로 돌아간다.
  back,

  /// [ChatReply.target] 질문의 답을 바꾼다. 새 값을 함께 말했으면 values에 들어 있다.
  change,

  /// 관심 동네·나이대처럼 확인 카드에서만 고르는 것을 바꾸겠다고 했다.
  changeLater,

  /// 예산이 부족할 때 고르는 방향.
  rentCheap,
  rentAdjustHome,
  rentAdjustMoney,
  rentOtherWay,

  /// 지난 추천의 조건을 불러오겠다고 했다.
  pastConditions,

  /// '반려동물은 빼 줘'처럼 생활 분류 하나만 따로 빼 달라고 했다.
  excludeLifeCategory,

  /// 매물·웹 검색처럼 이 서비스가 하지 않는 일.
  unsupportedSearch,

  /// 계약·법률·정책처럼 도우미 챗봇이 맡는 일.
  assistantTopic,

  /// 들어줄 수 없는 요청.
  refused,
}

class ChatReply {
  const ChatReply({
    this.intent = ReplyIntent.answer,
    this.values = const {},
    this.priorities = const [],
    this.lastPriority,
    this.priorityTie = false,
    this.prioritySwap,
    this.unsupportedFactors = const [],
    this.ambiguousAnswer = false,
    this.target,
    this.saidRoomByName = false,
  });

  final ReplyIntent intent;

  /// 답변에서 알아들은 값. 알아듣지 못한 칸은 넣지 않는다.
  final Map<AnswerKey, Object> values;

  /// 말한 문장에서 읽은 우선순위 순서(겹치지 않게 앞순위부터 1~3개).
  final List<ScoreKind> priorities;

  /// '주거비는 상관없어'처럼 3순위로 두겠다고 한 항목.
  final ScoreKind? lastPriority;

  /// '둘 다 중요해', '다 똑같아'처럼 순서를 정하지 못한 말인지.
  final bool priorityTie;

  /// '통근이랑 주거 순서 바꿔 줘'처럼 순서를 맞바꿀 두 항목.
  final (ScoreKind, ScoreKind)? prioritySwap;

  /// 공원, 역까지 도보 시간처럼 아직 점수에 넣을 자료가 없는 조건.
  final List<String> unsupportedFactors;

  /// 두 가지를 함께 물었는데 '80 정도요'처럼 항목 이름 없이 답해 어느 쪽인지 모를 때.
  final bool ambiguousAnswer;

  final ChatQuestion? target;

  /// '원룸'처럼 크기를 뜻하는 말로 집 종류를 답했는지. 알아들은 방법을 알려 준다.
  final bool saidRoomByName;
}

abstract interface class ChatRepository {
  /// 말한 문장을 알아듣는다. 추측하지 않고 모르는 값은 비워 둔다.
  Future<ChatReply> interpret(String text, TalkContext context);

  /// 말한 생활 선호에서 생활유형을 읽는다.
  Future<LifeReading> readLifeType(List<LifeSource> sources);
}

abstract interface class PlaceRepository {
  /// 역과 건물을 이름으로 찾는다. 빈 글자면 자주 찾는 곳을 준다.
  Future<List<Place>> search(String text);
}

abstract interface class PlanRepository {
  /// 아는 금액이 하나도 없으면 null이다.
  Future<FinanceSummary?> calculateFinance(
    FinanceInput input,
    RecommendRequest request,
  );

  /// 낼 수 있는 월세를 비슷한 조건의 지난 거래와 견준다.
  Future<RentPlan> compareRent(FinanceInput input, RecommendRequest request);
}

abstract interface class RecommendationRepository {
  /// 계산이 어디까지 왔는지 [recommend]의 [onStage]로 알려 주는지.
  /// 서버가 단계를 주지 않으면 false다.
  bool get reportsStages;

  /// 확정 조건으로 추천한다. 비회원이면 이름·순위·종합 점수만 온다.
  /// [onStage]는 계산이 어디까지 왔는지 알려 준다.
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  });
}

/// 서울 지도 그림과 가는 길.
abstract interface class MapRepository {
  Future<SeoulMap> seoul();

  /// 출근하는 곳의 자리.
  Future<MapSpot> spotOf(String destination);

  /// 출발 지점 번호마다 가는 길. 첫 번째가 가장 좋은 길이고, 없으면 빈 목록이다.
  Future<Map<int, List<CommuteRoute>>> routes(
    String admCode,
    String destination,
  );
}

/// 회원의 최근 추천과 지난번 비중. 비회원은 부르지 않는다.
abstract interface class RecordRepository {
  /// 새것부터. 고정하지 않은 추천은 최근 10개, 고정한 추천은 5개까지 남는다.
  Future<List<PastRecommendation>> recents();

  /// 아직 추천이 없는 회원에게 보여 줄 가상 인물의 추천.
  Future<List<ExampleRecommendation>> examples();
  Future<void> save(PastRecommendation item);

  /// 고정이 이미 5개면 false를 준다.
  Future<bool> setPinned(String id, {required bool pinned});
  Future<void> delete(String id);
  Future<WeightSettings?> lastWeights();
  Future<void> saveWeights(WeightSettings settings);
}

/// 계약서 확인. 사용자가 직접 가린 파일만 받고, 덜 가린 곳이 있는지만 본다(결정 25번).
abstract interface class ContractRepository {
  Future<MaskCheck> checkMask(SampleContract sample);

  /// 사용자가 분석을 시작한 뒤에만 부른다.
  Future<ContractRead> read(SampleContract sample);
  Future<List<ContractClause>> clauses(SampleContract sample);

  /// 올린 파일과 읽은 내용을 모두 지운다.
  Future<void> delete();
}

abstract interface class LegalRepository {
  Future<List<LegalTopic>> topics();
  Future<List<LegalOffice>> offices();

  /// 근거를 찾지 못하면 답을 지어내지 않고 null을 준다.
  Future<LegalAnswer?> ask(String question);
}

abstract interface class PolicyRepository {
  /// [ageBand]를 알면 나이가 확실히 다른 정책을 따로 뺀다.
  Future<PolicyList> list({String? ageBand});

  /// 답을 저장하지 않고 조건만 견준다.
  Future<PolicyCheck> check(String policyId, PolicyAnswers answers);
}

/// 회원의 내 정보. 비회원은 부르지 않는다.
abstract interface class ProfileRepository {
  /// 나이대, 하는 일, 함께 살 사람. 고르지 않은 칸은 넣지 않는다.
  Future<Map<String, String>> basicInfo();
  Future<void> saveBasicInfo(Map<String, String> info);

  /// 저장하기를 고른 정책 답. 저장한 적이 없으면 null이다.
  Future<SavedPolicyInfo?> policyInfo();

  /// 확인한 날은 저장하는 쪽이 오늘로 적는다. 같은 답을 다시 저장해도 날짜가 바뀐다.
  Future<SavedPolicyInfo> savePolicyInfo(PolicyAnswers answers);
  Future<void> deletePolicyInfo();
  Future<Set<String>> savedPolicies();
  Future<void> setPolicySaved(String id, {required bool saved});
}

/// 회원의 집 점검표. 새것부터 준다.
abstract interface class VisitRepository {
  Future<List<VisitSheet>> sheets();
  Future<void> save(VisitSheet sheet);
  Future<void> delete(String id);
}

/// 회원의 알림함과 일정.
abstract interface class NoticeRepository {
  Future<NoticeSettings> settings();
  Future<void> saveSettings(NoticeSettings settings);

  /// 확인하지 않은 것, 날짜가 가까운 것부터 준다.
  Future<List<Notice>> notices();
  Future<void> markRead(Iterable<String> ids);
  Future<void> setDone(String id, {required bool done});
  Future<List<PolicyDeadline>> policyDeadlines();

  /// 이사일마다 따로 남긴 준비 목록. 서버로 보내지 않고 기기에만 둔다(12-28 결정).
  Future<Set<String>> movingChecks(DateTime movingDate);
  Future<void> setMovingCheck(
    DateTime movingDate,
    String task, {
    required bool checked,
  });
}
