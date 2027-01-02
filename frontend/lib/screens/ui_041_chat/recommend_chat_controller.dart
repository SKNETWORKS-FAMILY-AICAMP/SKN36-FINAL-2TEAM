import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';

import '../../data/guest_session.dart';
import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../data/models/finance.dart';
import '../../data/models/life_type.dart';
import '../../data/models/recommendation.dart';
import '../../data/repositories.dart';
import '../../widgets/formatters.dart';
import '../../widgets/private_input.dart';
import 'chat_texts.dart';

/// 말풍선 아래에 함께 보여 줄 버튼.
enum MessageAction { goAssistant, openPastList }

class ChatMessage {
  const ChatMessage.bot(this.text, {this.action, this.notedLine})
    : fromUser = false;
  const ChatMessage.user(this.text)
    : fromUser = true,
      action = null,
      notedLine = null;

  final String text;
  final bool fromUser;
  final MessageAction? action;

  /// 좁은 화면에서 방금 알아들은 값을 말풍선 아래 한 줄로 보여 줄 글자.
  final String? notedLine;
}

/// 오른쪽 '내 조건' 패널의 한 줄.
class SidePanelItem {
  const SidePanelItem({
    required this.id,
    required this.label,
    required this.value,
    required this.filled,
    this.confirmed,
  });

  final String id;
  final String label;
  final String value;
  final bool filled;

  /// null이면 상태 배지를 보여 주지 않는다.
  final bool? confirmed;
}

enum RecommendPhase { idle, loading, ready, failed }

/// 확인 카드를 낼 수 없는 이유. 화면은 해당하는 칸으로 옮겨 준다.
enum ReviewProblem {
  place('출근하는 곳을 골라 주세요. 없으면 통근시간을 계산할 수 없어요.'),
  commute('희망 통근시간을 골라 주세요. 시간이 없으면 통근 점수를 계산할 수 없어요.'),
  income('한 달 실수령액을 적어 주세요. 낼 수 있는 월세를 계산할 때 필요해요.'),
  expenses('독립 후 한 달 생활비를 적어 주세요. 낼 수 있는 월세를 계산할 때 필요해요.'),
  savingGoal('매달 저축할 돈을 적어 주세요. 저축하지 않으면 0을 적으면 돼요.'),
  depositRange('최소 보증금이 최대 보증금보다 커요. 다시 적어 주세요.'),
  sizeRange('전용면적 최소가 최대보다 커요. 다시 적어 주세요.'),
  sizeWithHouse('단독·다가구는 전용면적을 알 수 없어요. 전용면적을 비우거나 다른 집 종류를 함께 골라 주세요.');

  const ReviewProblem(this.message);
  final String message;
}

/// 생활유형을 정했을 때 추천 화면이 어떻게 바뀌는지.
enum LifeTypeEffect { same, review, editing }

/// 추천 챗봇의 상태:
/// 자유 대화(돈 → 집 → 우선순위 → 생활) → 확인 카드 → 생활유형 분류·확인 → 추천 결과.
///
/// 비회원의 대화는 이 객체 안에만 있다. 정한 값과 추천 결과만
/// [GuestSession]이 사용자 기기에 최대 1시간 보관한다(결정 24번).
class RecommendChatController extends ChangeNotifier {
  RecommendChatController(
    this._repositories,
    this._guestSession, {
    this.minThinking = Duration.zero,
  });

  final AppRepositories _repositories;
  final GuestSession _guestSession;

  /// 생각하는 모습을 보여 주는 최소 시간. 앱 기본값은 1초다.
  final Duration minThinking;
  bool _disposed = false;

  // ---- 대화 ----
  final List<ChatMessage> messages = [];
  bool busy = false;
  bool isBigThinking = false;
  String thinkingLabel = '생각하는 중';
  bool lastSendFailed = false;

  /// 챗봇 대신 직접 적는 카드를 보여 주는 중인지.
  bool manual = false;
  RentMenu? rentMenu;
  bool _started = false;
  bool _isOpenTurn = false;
  int _userTurnCount = 0;
  int _retries = 0;

  /// 지금 묻는 대표 질문의 순서. [ChatQuestion.values]의 길이와 같으면 질문이 끝난 것이다.
  int step = 0;

  /// 지금 한 차례에 함께 묻고 있는 질문(최대 2개). 열린 첫 질문에서는 비어 있다.
  List<ChatQuestion> activeQuestions = const [];

  /// '이전 질문'으로 돌아가기 위해 남겨 둔 질문 기록.
  final List<ChatQuestion> _questionHistory = [];

  /// 앞 질문으로 돌아가 다시 묻는 중이면, 답한 뒤 돌아올 질문의 순서.
  int? _returnTo;

  /// 필수 항목을 두 번 물은 뒤 마지막 확인 카드에서 적기로 미룬 기록.
  final Set<ChatQuestion> _deferredRequired = {};
  bool _sizeSkipped = false;

  // ---- 우선순위 대화 상태 ----
  ScoreKind? _firstPriority;
  ScoreKind? _lastPriority;
  bool _priorityTieAsked = false;
  bool _notifiedCommuteCutoff = false;

  // ---- 오른쪽 패널 변화 표시 ----
  int turnId = 0;
  Set<String> freshRowKeys = const {};
  Map<String, String> previousRowValues = const {};
  String? _pendingNotedLine;

  // ---- 정한 값 ----
  Answers answers = Answers();
  RentPlan plan = RentPlan.unknown;
  FinanceSummary? financeSummary;
  bool financeShown = false;

  /// 결과를 본 뒤 고치는 중이면, 고치기 전의 값.
  Answers? _beforeEdit;
  WeightSettings? lastWeights;

  // ---- 추천 ----
  RecommendPhase phase = RecommendPhase.idle;
  RecommendStage stage = RecommendStage.loadRegions;
  String? loadingReason;
  String? failureMessage;
  RecommendationResult? result;
  bool onlyEligible = false;
  bool wholeSeoul = false;

  /// 다시 추천받기 전의 서울 전체 순위. 동 코드로 찾는다.
  Map<String, int?>? previousRanks;
  bool lifeTypeChanged = false;

  // ---- 회원 ----
  List<PastRecommendation> _recents = const [];

  /// 회원이 이 대화의 조건을 계정에 옮기지 않기로 했는지.
  bool _keepsOffAccount = false;

  // ---- 생활유형 (확인 카드 확인 뒤 분류 → 사용자 확인 뒤 추천) ----
  LifeReading lifeReading = const LifeReading();
  String lifeNote = '';
  bool isAskingExtraLife = false;
  bool isChoosingLifeType = false;
  bool _askedExtraLife = false;
  bool lifeSourcesChanged = false;
  bool lifePickedByHand = false;
  final Map<LifeSourceKind, (String, String)> _said = {};
  final List<String> _freeLifeTalks = [];
  String? _lifeSourceKey;

  /// 계산을 시작한 순서. 늦게 끝난 옛 계산이 새 값을 덮어쓰지 못하게 한다.
  int _generation = 0;
  int _planGeneration = 0;
  int _lifeGeneration = 0;

  static const _questions = ChatQuestion.values;

  ChatQuestion? get question => questionsDone ? null : _questions[step];

  /// 직접 입력 카드에서 보여 줄 질문 목록.
  List<ChatQuestion> get manualQuestions =>
      activeQuestions.isNotEmpty ? activeQuestions : [?question];

  bool get questionsDone => step >= _questions.length;
  bool get isAskingAgain => _returnTo != null;
  bool get isEditing => _beforeEdit != null;
  bool get isMember => _repositories.auth.member != null;
  bool get canGoBack =>
      !questionsDone && (_questionHistory.isNotEmpty || step > 0);

  /// 지금 차례가 선택 항목 하나일 때만 건너뛰기 링크를 보여 준다.
  String? get currentSkipLabel {
    if (isAskingExtraLife) return '직접 유형 고르기';
    return !_isOpenTurn && activeQuestions.length == 1
        ? skipLabel(activeQuestions.single)
        : null;
  }

  /// 가짜 추천처럼 계산 단계를 알려 주는지. 서버 추천은 false다.
  bool get reportsRecommendStages => _repositories.recommendation.reportsStages;

  /// 질문이 끝나고 확인 카드를 보고 있거나, 결과를 본 뒤 고치는 중.
  bool get isReviewing =>
      questionsDone &&
      !isAskingExtraLife &&
      !isChoosingLifeType &&
      (isEditing || phase == RecommendPhase.idle);

  /// 지난 내용을 이어서 할지 먼저 물어야 하는지. 고르기 전에는 다른 일을 하지 않는다.
  bool get asksToResume => !inBudgetLab && _guestSession.hasFound;
  bool get inBudgetLab => _repositories.budgetLab != null;
  BudgetTurn? budgetTurn;
  Timer? _labExpiry;

  void resetBudgetLab() {
    _generation++;
    _labExpiry?.cancel();
    messages.clear();
    budgetTurn = null;
    busy = false;
    lastSendFailed = false;
    _say('예산 계산 연습이에요. 실제 개인정보 대신 예시 금액을 입력해 주세요.');
    _say('매달 받는 실수령액과 생활비, 저축 목표를 알려 주세요. 한 번에 적어도 괜찮아요.');
    _notify();
  }

  Future<void> sendBudget(String text, {bool confirm = false}) async {
    if (busy || !inBudgetLab || (confirm && budgetTurn?.canConfirm != true)) {
      return;
    }
    // 초기화 이전에 보낸 요청이 뒤늦게 도착해도 새 화면을 덮지 않는다.
    final ticket = ++_generation;
    busy = true;
    lastSendFailed = false;
    thinkingLabel = confirm ? '예산을 계산하고 있어요' : '금액을 확인하고 있어요';
    _notify();
    try {
      final next = await _repositories.budgetLab!.send(
        text,
        budgetTurn?.values ?? const {},
        confirm: confirm,
      );
      if (_disposed || ticket != _generation) return;
      messages.add(ChatMessage.user(text));
      budgetTurn = next;
      _say(next.message);
      _labExpiry?.cancel();
      _labExpiry = Timer(const Duration(hours: 1), resetBudgetLab);
    } on DataException catch (error) {
      if (_disposed || ticket != _generation) return;
      lastSendFailed = true;
      _say(error.message);
    } finally {
      if (!_disposed && ticket == _generation) {
        busy = false;
        _notify();
      }
    }
  }

  bool get keepsOnDevice => _guestSession.isAvailable;

  /// 새로 시작하거나 지난 조건을 불러오면 지워지는 내용이 있는지.
  bool get hasProgress =>
      _userTurnCount > 0 || step > 0 || answers.hasAnyCondition || asksToResume;

  int get _handledCount => _questions.where(_isHandled).length;

  double get progress => !questionsDone
      ? _handledCount / (_questions.length + 2)
      : isReviewing
      ? .86
      : (isAskingExtraLife || isChoosingLifeType)
      ? .94
      : 1;

  String get progressLabel {
    if (_isOpenTurn && !questionsDone) return '자유롭게 이야기 시작';
    return switch (question) {
      final now? =>
        '${now.part} · 챙긴 항목 $_handledCount / ${_questions.length}'
            '${isAskingAgain ? ' · 다시 고르기' : ''}',
      null when isAskingExtraLife || isChoosingLifeType => '생활유형 확인',
      null when isReviewing => '조건·예산·우선순위 확인',
      null when phase == RecommendPhase.failed => '추천을 끝내지 못했어요',
      null => '추천 결과',
    };
  }

  List<String> get examples {
    if (isAskingExtraLife) {
      return const [
        '퇴근하고 헬스장 자주 가고 주말에는 장 봐서 집밥 해 먹어요',
        '강아지랑 살고 집 근처에 편의점이 가까우면 좋겠어요',
        '스터디카페에서 공부하거나 맛집 찾아다니는 걸 좋아해요',
      ];
    }
    return questionsDone
        ? const []
        : bundleExamples(
            _isOpenTurn ? const [] : activeQuestions,
            plan,
            rentMenu,
            firstPriority: _firstPriority,
            lastPriority: _lastPriority,
          );
  }

  /// 불러올 수 있는 지난 추천. 지금 화면에 나온 추천은 바로 고칠 수 있어서 뺀다.
  List<PastRecommendation> get pastChoices => [
    for (final item in recentsInOrder)
      if (item.id != result?.id) item,
  ];

  /// 가장 최근 추천이 맨 위, 고정한 추천이 그 아래, 나머지는 최근 순서.
  List<PastRecommendation> get recentsInOrder => _recents.isEmpty
      ? const []
      : [
          _recents.first,
          ..._recents.skip(1).where((item) => item.isPinned),
          ..._recents.skip(1).where((item) => !item.isPinned),
        ];

  // ---- 오른쪽 패널 항목과 변화 비교 ----

  List<SidePanelItem> get sidePanelRows {
    String financeText(FinanceKey key) {
      final won = answers.finance[key];
      return won == null ? '아직 비어 있어요' : formatManwon(won);
    }

    String shorten(String text) {
      final items = text.split(', ');
      return items.length > 5
          ? '${items.take(4).join(', ')} 외 ${items.length - 4}개'
          : text;
    }

    final maxRent = plan.maxRentWon;
    return [
      for (final key in const [
        FinanceKey.income,
        FinanceKey.expenses,
        FinanceKey.savingGoal,
      ])
        SidePanelItem(
          id: 'finance:${key.name}',
          label: key.label,
          value: financeText(key),
          filled: answers.finance[key] != null,
        ),
      for (final key in ConditionKey.values) ...[
        if (key == ConditionKey.rent && maxRent != null)
          SidePanelItem(
            id: 'plan:maxRent',
            label: '낼 수 있는 월세',
            value: formatManwon(maxRent),
            filled: true,
          ),
        SidePanelItem(
          id: 'condition:${key.name}',
          label: key.label,
          value: shorten(describeCondition(key, answers)),
          filled: answers.field(key).hasValue,
          confirmed: answers.field(key).hasValue
              ? answers.field(key).confirmed
              : null,
        ),
      ],
      if (answers.hasSize)
        SidePanelItem(
          id: 'size',
          label: '전용면적',
          value: sizeText(answers.size!),
          filled: true,
        ),
      SidePanelItem(
        id: 'priorities',
        label: '우선순위',
        value: answers.hasPriorities
            ? describePriorities(answers.priorities)
            : '아직 비어 있어요',
        filled: answers.hasPriorities,
      ),
      if (answers.lifeType case final type?)
        SidePanelItem(
          id: 'lifeType',
          label: '생활유형',
          value: type.label,
          filled: true,
          confirmed: true,
        ),
    ];
  }

  Map<String, (String label, String value)> _filledSnapshot() => {
    for (final row in sidePanelRows)
      if (row.filled && row.id != 'plan:maxRent')
        row.id: (row.label, row.value),
  };

  void _recordDiff(Map<String, (String label, String value)> before) {
    final after = _filledSnapshot();
    final fresh = <String>{};
    final previous = <String, String>{};
    final noted = <String>[];
    for (final MapEntry(key: id, value: (label, nowVal)) in after.entries) {
      final prev = before[id]?.$2;
      if (prev == nowVal) continue;
      fresh.add(id);
      if (prev != null && prev.isNotEmpty) {
        previous[id] = prev;
        noted.add('$label $prev → $nowVal');
      } else {
        noted.add('$label $nowVal');
      }
    }
    if (fresh.isNotEmpty) {
      turnId++;
      freshRowKeys = Set.unmodifiable(fresh);
      previousRowValues = Map.unmodifiable(previous);
      _pendingNotedLine = '적어 둔 것: ${noted.join(' · ')}';
    } else {
      freshRowKeys = const {};
      previousRowValues = const {};
      _pendingNotedLine = null;
    }
  }

  // ------------------------------------------------------------ 시작과 끝 --

  /// 처음 들어왔을 때 한 번만 인사하고 열린 질문을 건넨다.
  Future<void> start() async {
    if (_started || asksToResume) return;
    _started = true;
    if (inBudgetLab) {
      resetBudgetLab();
      return;
    }
    _isOpenTurn = true;
    step = 0;
    activeQuestions = const [];
    _say(greeting);
    _say(firstOpenPrompt);
    notifyListeners();
  }

  /// 랜딩에서 고른 말로 시작한다. 들은 값은 바로 적고 빠진 항목을 이어 묻는다.
  Future<void> startWith(ConditionKey key, Object value) async {
    if (inBudgetLab) return start();
    if (asksToResume) return;
    _started = true;
    _isOpenTurn = false;
    _say(greeting);
    final before = _filledSnapshot();
    answers.conditions[key] = ConditionField(value: value);
    await _refreshPlan();
    _recordDiff(before);
    final word = describeCondition(key, answers);
    messages.add(
      ChatMessage.user(
        key == ConditionKey.destination
            ? '${withDirection(word)} 출근해요'
            : '월세 ${withDirection(word)} 시작하고 싶어요',
      ),
    );
    _syncNextQuestions();
    final echo = key == ConditionKey.destination
        ? '출근하는 곳을 ${withDirection(word)} 적어 두었어요.'
        : '월세를 ${withDirection(word)} 적어 두었어요.';
    _say(
      askBundleText(activeQuestions, answers, plan, echo: echo),
      attachNoted: true,
    );
    _changed();
  }

  /// "이어서 하기". 말풍선은 되살리지 않고 정한 값, 진행 단계, 추천 결과만 되살린다.
  Future<void> resume() async {
    final found = _guestSession.takeFound();
    if (found == null) {
      _say('보관한 지 1시간이 지나 지난 내용은 지웠어요. 처음부터 다시 도와드릴게요.');
      await start();
      return;
    }
    _started = true;
    _isOpenTurn = false;
    answers = found.answers;
    financeShown = found.financeShown;
    step = math.min(found.step, _questions.length);
    isChoosingLifeType = found.isChoosingLifeType;
    result = found.result;

    // 옛 형식(우선순위 순서 없음, 또는 분류 단계만 있고 확인한 생활유형 없음)은 짐작하지 않고 다시 확인받는다.
    final missingLegacyPriority =
        !answers.hasPriorities && (step >= _questions.length || result != null);
    final missingLegacyLifeType =
        !missingLegacyPriority &&
        answers.lifeType == null &&
        (found.hadLegacyLifeLevels || result != null);

    if (missingLegacyPriority) {
      result = null;
      phase = RecommendPhase.idle;
      isChoosingLifeType = false;
      step = ChatQuestion.priority.index;
      activeQuestions = const [ChatQuestion.priority];
    } else if (missingLegacyLifeType) {
      result = null;
      phase = RecommendPhase.idle;
      step = _questions.length;
      isChoosingLifeType = true;
    } else if (result != null) {
      phase = RecommendPhase.ready;
      isChoosingLifeType = false;
    }

    await _refreshPlan();
    if (isChoosingLifeType || answers.lifeType != null) {
      await _refreshLife();
    }
    final known = [
      for (final key in ConditionKey.values)
        if (answers.field(key).hasValue)
          '${key.label} ${describeCondition(key, answers)}',
      if (answers.hasPriorities)
        '우선순위 ${describePriorities(answers.priorities)}',
      if (answers.lifeType case final type?) '생활유형 ${type.label}',
      if (plan.maxRentWon case final maxRent?)
        '낼 수 있는 월세 ${formatManwon(maxRent)}',
    ];
    _say(
      '이전에 입력한 조건을 불러왔어요. ${known.isEmpty ? '아직 채운 조건은 없어요.' : known.join(' · ')}',
    );
    if (missingLegacyPriority) {
      _say(
        '우선순위 방식이 바뀌어 순서를 한 번만 여쭤볼게요. ${plainQuestion(ChatQuestion.priority)}',
      );
    } else if (missingLegacyLifeType) {
      _say('생활유형 방식이 바뀌어 아래 카드에서 유형을 한 번만 확인해 주세요.');
    } else if (!questionsDone) {
      _syncNextQuestions(minStep: step);
      if (questionsDone) {
        await _openReview();
      } else {
        _askNow();
      }
    } else if (isChoosingLifeType) {
      _say('아래 카드에서 생활유형을 확인하고 추천을 받아 주세요.');
    } else if (result == null) {
      _say('아래 확인 카드에서 이어서 확인해 주세요.');
    }
    _notify();
  }

  /// "지우고 새로 시작", "처음부터 다시 하기".
  Future<void> startOver() async {
    _guestSession.takeFound();
    _reset();
    await start();
    await _guestSession.clear();
  }

  void _reset() {
    _generation++;
    messages.clear();
    answers = Answers();
    plan = RentPlan.unknown;
    financeSummary = null;
    financeShown = false;
    _started = false;
    _isOpenTurn = false;
    _userTurnCount = 0;
    _questionHistory.clear();
    _deferredRequired.clear();
    _sizeSkipped = false;
    _firstPriority = null;
    _lastPriority = null;
    _priorityTieAsked = false;
    _notifiedCommuteCutoff = false;
    freshRowKeys = const {};
    previousRowValues = const {};
    _pendingNotedLine = null;
    _moveTo(0);
    activeQuestions = const [];
    _beforeEdit = null;
    phase = RecommendPhase.idle;
    failureMessage = null;
    result = null;
    onlyEligible = false;
    wholeSeoul = false;
    previousRanks = null;
    lifeTypeChanged = false;
    _keepsOffAccount = false;
    lifeReading = const LifeReading();
    lifeNote = '';
    isAskingExtraLife = false;
    isChoosingLifeType = false;
    _askedExtraLife = false;
    lifeSourcesChanged = false;
    lifePickedByHand = false;
    _said.clear();
    _freeLifeTalks.clear();
    _lifeSourceKey = null;
  }

  /// 지난 추천의 조건을 확인 카드에 채운다. 바로 계산하지 않는다.
  void reuse(PastRecommendation item) {
    _guestSession.takeFound();
    _reset();
    _started = true;
    _isOpenTurn = false;
    step = _questions.length;
    answers = item.answers.copy();
    if (!answers.hasPriorities) {
      answers.setPriorities(defaultPriorityOrder);
    }
    _say(
      '${withObject(item.title)} 추천받을 때의 조건을 불러왔어요. 고칠 것이 있으면 고친 뒤 ‘이 조건으로 동네 찾기’를 눌러 주세요.',
    );
    notifyListeners();
    _refreshAll();
  }

  /// 값이 바뀌었을 때 부른다. 보기만 할 때는 부르지 않는다.
  void _changed() {
    _keepOnDevice();
    _notify();
  }

  void _keepOnDevice() {
    // 회원의 값은 기기에 두지 않는다. 고치는 중에는 아직 정한 값이 아니다.
    if (isMember || asksToResume || isEditing) return;
    if (_userTurnCount == 0 && step == 0 && !answers.hasAnyCondition) return;
    _guestSession.save(
      GuestSnapshot(
        answers: answers.copy(),
        step: _returnTo ?? step,
        financeShown: financeShown,
        isChoosingLifeType: isChoosingLifeType,
        result: phase == RecommendPhase.ready ? result : null,
      ),
    );
  }

  // ---------------------------------------------------------------- 대화 --

  bool _isHandled(ChatQuestion q) => switch (q) {
    ChatQuestion.income =>
      answers.finance[FinanceKey.income] != null ||
          _deferredRequired.contains(ChatQuestion.income),
    ChatQuestion.expenses =>
      answers.finance[FinanceKey.expenses] != null ||
          _deferredRequired.contains(ChatQuestion.expenses),
    ChatQuestion.saving =>
      answers.finance[FinanceKey.savingGoal] != null ||
          _deferredRequired.contains(ChatQuestion.saving),
    ChatQuestion.deposit => _conditionHandled(ConditionKey.deposit),
    ChatQuestion.place =>
      answers.field(ConditionKey.destination).hasValue ||
          _deferredRequired.contains(ChatQuestion.place),
    ChatQuestion.commute =>
      answers.field(ConditionKey.commute).hasValue ||
          _deferredRequired.contains(ChatQuestion.commute),
    ChatQuestion.housing => _conditionHandled(ConditionKey.housing),
    ChatQuestion.size => answers.size != null || _sizeSkipped,
    ChatQuestion.rent => _conditionHandled(ConditionKey.rent),
    ChatQuestion.priority => answers.hasPriorities,
    ChatQuestion.facilities => _conditionHandled(ConditionKey.facilities),
  };

  bool _conditionHandled(ConditionKey key) {
    final field = answers.field(key);
    return field.hasValue || field.unknown || field.deleted;
  }

  /// 아직 비어 있는 다음 질문을 최대 두 가지까지 고른다.
  void _syncNextQuestions({int minStep = 0}) {
    ChatQuestion? first;
    for (var i = minStep; i < _questions.length; i++) {
      if (!_isHandled(_questions[i])) {
        first = _questions[i];
        break;
      }
    }
    first ??= _questions.where((q) => !_isHandled(q)).firstOrNull;
    if (first == null) {
      step = _questions.length;
      activeQuestions = const [];
      return;
    }
    step = first.index;
    final canBundle =
        !isAskingAgain &&
        _retries == 0 &&
        first != ChatQuestion.rent &&
        first != ChatQuestion.priority &&
        first != ChatQuestion.facilities;
    if (!canBundle) {
      activeQuestions = [first];
      return;
    }
    ChatQuestion? second;
    for (var i = first.index + 1; i < _questions.length; i++) {
      final candidate = _questions[i];
      if (candidate.part != first.part) break;
      if (candidate == ChatQuestion.rent) continue;
      if (!_isHandled(candidate)) {
        second = candidate;
        break;
      }
    }
    activeQuestions = [first, ?second];
  }

  /// 답변을 보낸다. 개인정보로 보이면 대화에 남기지 않고 false를 돌려준다.
  Future<bool> send(String raw) async {
    final text = raw.trim();
    if (text.isEmpty || busy || asksToResume) return true;
    if (looksPrivate(text)) return false;
    if (inBudgetLab) {
      await sendBudget(text);
      return true;
    }
    lastSendFailed = false;
    final firstTalk = _userTurnCount == 0 && _isOpenTurn;
    final extraLifeTurn = isAskingExtraLife;
    _userTurnCount++;
    messages.add(ChatMessage.user(text));
    await _work(
      bigThinking:
          extraLifeTurn || firstTalk || text.length >= 36 && _isOpenTurn,
      label: extraLifeTurn
          ? '생활 이야기를 살펴보고 있어요'
          : firstTalk
          ? '이야기를 읽고 있어요'
          : '생각하는 중',
      job: () async {
        final asked = extraLifeTurn
            ? const [ChatQuestion.facilities]
            : _isOpenTurn
            ? const <ChatQuestion>[]
            : activeQuestions;
        final reply = await _repositories.chat.interpret(
          text,
          TalkContext(
            question: asked.firstOrNull ?? question,
            asked: asked,
            askingAgain: isAskingAgain,
            rentLevel: asked.contains(ChatQuestion.rent) ? plan.level : null,
          ),
        );
        if (extraLifeTurn) {
          await _handleExtraLifeReply(reply, text);
        } else {
          await _handleReply(reply, text);
        }
      },
    );
    return true;
  }

  /// 답을 준비하는 동안 다른 입력을 막고, 최소 표시 시간(기본 1초)을 지킨다.
  Future<void> _work({
    required Future<void> Function() job,
    bool bigThinking = false,
    String label = '생각하는 중',
  }) async {
    busy = true;
    isBigThinking = bigThinking;
    thinkingLabel = label;
    final watch = Stopwatch()..start();
    notifyListeners();
    try {
      await job();
    } on DataException {
      lastSendFailed = true;
      if (isAskingExtraLife) {
        isAskingExtraLife = false;
        isChoosingLifeType = true;
        _say('지금은 AI가 생활 이야기를 읽지 못했어요. 아래에서 10가지 생활유형을 직접 골라 계속할 수 있어요.');
      } else {
        if (_isOpenTurn) {
          _isOpenTurn = false;
          _syncNextQuestions();
        }
        manual = !questionsDone;
        _say(
          manual
              ? '지금은 AI가 답하지 못했어요. 직접 입력하기 카드로 끝까지 진행할 수 있어요.'
              : isChoosingLifeType
              ? '지금은 AI가 답하지 못했어요. 아래 생활유형 카드에서 유형을 골라 계속할 수 있어요.'
              : isReviewing
              ? '지금은 AI가 답하지 못했어요. 아래 확인 카드에서 직접 고치며 계속할 수 있어요.'
              : '지금은 AI가 답하지 못했어요. 추천 결과는 그대로 볼 수 있어요.',
        );
      }
    } finally {
      final elapsed = watch.elapsed;
      if (minThinking > elapsed) {
        await Future<void>.delayed(minThinking - elapsed);
      }
      busy = false;
      isBigThinking = false;
      _changed();
    }
  }

  Future<void> _handleExtraLifeReply(ChatReply reply, String text) async {
    if (_handleGlobalIntent(reply)) return;
    if (reply.intent != ReplyIntent.skip &&
        reply.intent != ReplyIntent.declined) {
      if (reply.values[AnswerKey.facilities] case final List<String> list
          when list.isNotEmpty) {
        answers.conditions[ConditionKey.facilities] = ConditionField(
          value: list,
          confirmed: true,
        );
      }
      if (!_freeLifeTalks.contains(text)) _freeLifeTalks.add(text);
      _said[LifeSourceKind.note] = (text, text);
    }
    _lifeSourceKey = null;
    await _refreshLife();
    isAskingExtraLife = false;
    isChoosingLifeType = true;
    if (lifeReading.type != null) {
      _say('알려 주신 생활 모습을 바탕으로 생활유형을 정리했어요. 아래 카드에서 확인하고 추천을 시작해 주세요.');
    } else {
      _say('말씀만으로는 한 가지 유형으로 단정하기 어려워요. 마음대로 정하지 않고 10가지 유형을 모두 보여 드릴게요.');
    }
  }

  bool _handleGlobalIntent(ChatReply reply) {
    switch (reply.intent) {
      case ReplyIntent.refused:
        _say('그 요청은 도와드릴 수 없어요. 동네를 찾는 이야기를 이어 갈게요.');
        return true;
      case ReplyIntent.unsupportedSearch:
        _say('매물 찾기는 하지 않아요. 추천받은 동네를 직방이나 다방에서 검색해 보세요.');
        return true;
      case ReplyIntent.assistantTopic:
        _say(
          '그 이야기는 도우미 챗봇이 도와드릴 수 있어요. 옮겨 드릴까요?',
          action: MessageAction.goAssistant,
        );
        return true;
      case ReplyIntent.excludeLifeCategory:
        _say('분류를 따로 뺄 수는 없어요. 다른 유형을 고를 수 있어요.');
        return true;
      case ReplyIntent.pastConditions:
        if (pastChoices.isNotEmpty) {
          _say('지난 추천에서 불러올 조건을 골라 주세요.', action: MessageAction.openPastList);
          return true;
        }
        _say(isMember ? '불러올 지난 추천이 아직 없어요.' : '지난 조건은 로그인한 회원만 불러올 수 있어요.');
        if (!questionsDone && !manual) {
          if (_isOpenTurn) {
            _isOpenTurn = false;
            _syncNextQuestions();
          }
          _askNow();
        }
        return true;
      default:
        return false;
    }
  }

  Future<void> _handleReply(ChatReply reply, String text) async {
    if (_handleGlobalIntent(reply)) return;

    if (reply.unsupportedFactors.isNotEmpty) {
      final names = reply.unsupportedFactors.join(', ');
      final particle = endsWithConsonant(names) ? '은' : '는';
      _say('말씀하신 $names$particle 아직 점수에는 넣지 못해요.');
    }

    if (manual) {
      return _say('아래 직접 입력하기 카드에서 확인하고 계속해 주세요.');
    }

    if (questionsDone && isChoosingLifeType) {
      return _say('아래 카드에서 생활유형을 확인하거나 ‘다른 유형 보기’에서 고른 뒤 추천을 시작해 주세요.');
    }

    // 질문이 끝난 뒤에도 확인 카드 상태에서 말로 조건이나 우선순위를 바꾸면 받아 준다.
    if (questionsDone && isReviewing && reply.intent == ReplyIntent.change) {
      await _changeEarlier(reply, text);
      return;
    }
    if (questionsDone) {
      return _say(
        isReviewing
            ? '고칠 내용은 아래 확인 카드에 직접 적어 주세요. 다 보셨으면 카드 맨 아래 버튼을 눌러 주세요.'
            : '조건이나 우선순위, 생활유형은 결과 위의 ‘조건·비중 바꾸기’나 ‘다른 유형 보기’에서 고칠 수 있어요.',
      );
    }

    switch (reply.intent) {
      case ReplyIntent.rentOtherWay:
        rentMenu = null;
        _askNow();
      case ReplyIntent.rentCheap:
        await _chooseCheapArea();
      case ReplyIntent.rentAdjustMoney:
        rentMenu = RentMenu.money;
        _say('어느 쪽을 다시 볼까요? 바꾸면 낼 수 있는 월세를 다시 계산해 드려요.');
      case ReplyIntent.rentAdjustHome:
        rentMenu = RentMenu.home;
        _say('무엇을 조정해 볼까요? 바꾸면 시세와 다시 견줘 드려요.');
      case ReplyIntent.keep:
        await _finishAskingAgain();
      case ReplyIntent.back:
        goToPreviousQuestion(fromChat: true);
      case ReplyIntent.changeLater:
        _say('관심 동네와 나이대는 질문이 끝난 뒤 확인 카드에서 고를 수 있어요.');
        if (_isOpenTurn) {
          _isOpenTurn = false;
          _syncNextQuestions();
        }
        _askNow();
      case ReplyIntent.change:
        await _changeEarlier(reply, text);
      default:
        isAskingAgain
            ? await _answerAgain(reply, text)
            : await _answer(reply, text);
    }
  }

  Future<void> _answer(ChatReply reply, String text) async {
    final wasOpen = _isOpenTurn;
    final askedBefore = wasOpen ? const <ChatQuestion>[] : [...activeQuestions];

    // 두 가지를 함께 물었는데 숫자만 답했으면 저장하지 않고 어느 항목인지 다시 묻는다.
    if (reply.ambiguousAnswer && askedBefore.length >= 2) {
      final labels = [
        for (final q in askedBefore)
          for (final k in q.keys) k.label,
      ].join('과 ');
      _say('말씀하신 숫자가 $labels 가운데 어느 쪽인가요? 항목 이름과 함께 알려 주세요.');
      return;
    }

    final skips =
        reply.intent == ReplyIntent.skip ||
        reply.intent == ReplyIntent.declined;
    final before = _filledSnapshot();

    if (askedBefore.isNotEmpty) {
      for (final q in askedBefore) {
        if (!_questionHistory.contains(q)) _questionHistory.add(q);
      }
    }

    var priorityPendingPrompt = false;
    String? priorityNotice;
    if (!skips) {
      _applyValues(reply, text);
      final (pending, notice) = _applyPriorityFromTalk(
        reply,
        text,
        priorityAsked: askedBefore.contains(ChatQuestion.priority),
      );
      priorityPendingPrompt = pending;
      priorityNotice = notice;
    } else if (askedBefore.contains(ChatQuestion.priority)) {
      final (pending, notice) = _handlePrioritySkip();
      priorityPendingPrompt = pending;
      priorityNotice = notice;
    }

    _isOpenTurn = false;
    await _refreshPlan();
    _recordDiff(before);
    _noteAll(reply);
    if (priorityNotice != null) _say(priorityNotice);

    if (priorityPendingPrompt) {
      step = ChatQuestion.priority.index;
      activeQuestions = const [ChatQuestion.priority];
      _retries = 0;
      if (priorityNotice == null) _askNow(attachNoted: true);
      return;
    }

    final heardSomething =
        reply.values.isNotEmpty ||
        reply.priorities.isNotEmpty ||
        reply.lastPriority != null ||
        reply.prioritySwap != null;

    if (!wasOpen && !heardSomething && askedBefore.isNotEmpty) {
      final firstAsked = askedBefore.first;
      if (skips) {
        if (!isRequiredQuestion(firstAsked)) {
          for (final q in askedBefore) {
            if (!isRequiredQuestion(q)) _markOptionalSkipped(q);
          }
          _say(_optionalSkipMessage(firstAsked, reply.intent));
          _retries = 0;
          await _advanceToNext();
          return;
        }
        if (_retries == 0) {
          _retries = 1;
          step = firstAsked.index;
          activeQuestions = [firstAsked];
          _say(retryHint(firstAsked.keys.first)!);
          return;
        }
        _deferredRequired.add(firstAsked);
        _retries = 0;
        _say(requiredLater(firstAsked.keys.first)!);
        await _advanceToNext();
        return;
      }

      if (_retries == 0) {
        _retries = 1;
        step = firstAsked.index;
        activeQuestions = [firstAsked];
        final hint = firstAsked.keys.isEmpty
            ? '주거비, 통근, 생활 가운데 중요한 순서로 말씀해 주세요. 예: 통근, 주거비, 생활'
            : retryHint(firstAsked.keys.first);
        _say(hint ?? askText(firstAsked, answers, plan));
        return;
      }
      _retries = 0;
      step = firstAsked.index;
      activeQuestions = [firstAsked];
      manual = true;
      _say('같은 항목을 두 번 알아듣지 못해 직접 입력하기 카드를 열었어요. 아는 내용만 적어 주세요.');
      return;
    }

    _retries = 0;
    final echo = wasOpen && heardSomething ? _echoHeard() : null;
    await _advanceToNext(echo: echo, attachNoted: true);
  }

  String? _echoHeard() {
    final parts = <String>[
      for (final row in sidePanelRows)
        if (freshRowKeys.contains(row.id)) '${row.label} ${row.value}',
    ];
    if (parts.isEmpty) return null;
    return '${parts.join(', ')}${endsWithConsonant(parts.last) ? '으로' : '로'} 적어 두었어요.';
  }

  void _markOptionalSkipped(ChatQuestion q) {
    if (q == ChatQuestion.size) {
      _sizeSkipped = true;
      return;
    }
    for (final key in q.keys) {
      if (key.condition case final conditionKey?) {
        answers.conditions[conditionKey] = const ConditionField(unknown: true);
      }
    }
  }

  String _optionalSkipMessage(ChatQuestion q, ReplyIntent intent) {
    if (q == ChatQuestion.facilities) {
      answers.conditions[ConditionKey.facilities] = const ConditionField(
        value: <String>[],
      );
      return '따로 꼭 필요한 시설은 없는 것으로 적어 둘게요.';
    }
    if (intent == ReplyIntent.declined) {
      return '말씀하지 않으셔도 괜찮아요. 이 항목은 비워 두고 이어 갈게요.';
    }
    return '잘 모르는 항목은 비워 두고 넘어갈게요. 마지막 확인 카드에서 언제든 고칠 수 있어요.';
  }

  /// 우선순위 말을 해석해 (계속 우선순위를 물어야 하는지, 안내 문구)를 돌려준다.
  (bool, String?) _applyPriorityFromTalk(
    ChatReply reply,
    String text, {
    required bool priorityAsked,
  }) {
    if (reply.prioritySwap case (final a, final b)) {
      final current = [...answers.effectivePriorities];
      final ia = current.indexOf(a);
      final ib = current.indexOf(b);
      if (ia >= 0 && ib >= 0) {
        current[ia] = b;
        current[ib] = a;
      }
      _said[LifeSourceKind.priority] = (text, describePriorities(current));
      return (false, _finalizePriorityOrder(current, swapped: true));
    }

    final hasSignal =
        reply.priorities.isNotEmpty ||
        reply.lastPriority != null ||
        reply.priorityTie;
    if (!hasSignal) return (false, null);

    _said[LifeSourceKind.priority] = (text, '');
    if (reply.lastPriority != null) _lastPriority = reply.lastPriority;

    if (reply.priorityTie) {
      if (!_priorityTieAsked) {
        _priorityTieAsked = true;
        if (reply.priorities.length == 1 && _firstPriority == null) {
          _firstPriority = reply.priorities.single;
        }
        final msg = _firstPriority != null
            ? '점수 비중을 맞추려면 남은 두 항목의 순서도 필요해요. 조금이라도 더 먼저 볼 하나만 골라 주실 수 있을까요?'
            : '세 항목의 비중($priorityRankWeightsText)을 맞추려면 순서가 필요해요. 주거비, 통근, 생활 가운데 가장 먼저 볼 하나만 골라 주세요.';
        return (true, msg);
      }
      final filled = _completeOrder([
        ?_firstPriority,
        ...reply.priorities,
      ], last: _lastPriority);
      return (
        false,
        _finalizePriorityOrder(
          filled,
          prefix:
              '순서를 정하기 어려우셔서 ${describePriorities(filled)} 순서로 먼저 맞춰 두었어요. 확인 카드에서 순서를 바꿀 수 있어요.',
        ),
      );
    }

    if (_firstPriority != null && _lastPriority == null) {
      final overridesSaveFirst =
          answers.saveMode &&
          (reply.priorities.length == 3 ||
              (reply.priorities.contains(_firstPriority) &&
                  reply.priorities.first != _firstPriority) ||
              RegExp(r'1\s*순위|첫\s*째|(?:제일|가장)\s*중요').hasMatch(text));
      if (overridesSaveFirst) {
        _firstPriority = null;
      } else {
        final next = reply.priorities
            .where((k) => k != _firstPriority)
            .toList();
        if (next.isNotEmpty) {
          final order = _completeOrder([_firstPriority!, ...next]);
          return (false, _finalizePriorityOrder(order));
        }
      }
    }
    if (_lastPriority != null) {
      final first =
          _firstPriority ??
          reply.priorities.where((k) => k != _lastPriority).firstOrNull;
      if (first != null && first != _lastPriority) {
        final order = _completeOrder([first], last: _lastPriority);
        return (false, _finalizePriorityOrder(order));
      }
      if (priorityAsked) {
        return (true, null);
      }
    }

    if (reply.priorities.length >= 2) {
      final order = _completeOrder(reply.priorities, last: _lastPriority);
      return (false, _finalizePriorityOrder(order));
    }
    if (reply.priorities.length == 1) {
      _firstPriority = reply.priorities.single;
      if (_lastPriority != null && _lastPriority != _firstPriority) {
        final order = _completeOrder([_firstPriority!], last: _lastPriority);
        return (false, _finalizePriorityOrder(order));
      }
      return (priorityAsked, null);
    }
    return (priorityAsked && !answers.hasPriorities, null);
  }

  (bool, String?) _handlePrioritySkip() {
    if (!_priorityTieAsked) {
      _priorityTieAsked = true;
      return (
        true,
        '우선순위에 따라 비중이 $priorityRankWeightsText으로 정해져요. 주거비, 통근, 생활 가운데 가장 먼저 볼 하나만 골라 주세요.',
      );
    }
    final order = _completeOrder([?_firstPriority], last: _lastPriority);
    return (
      false,
      _finalizePriorityOrder(
        order,
        prefix:
            '순서를 아직 정하기 어려우셔서 ${describePriorities(order)} 순서로 먼저 맞춰 두었어요. 확인 카드에서 순서를 바꿀 수 있어요.',
      ),
    );
  }

  List<ScoreKind> _completeOrder(List<ScoreKind> firsts, {ScoreKind? last}) {
    final order = <ScoreKind>[];
    for (final kind in firsts) {
      if (kind != last && !order.contains(kind)) order.add(kind);
    }
    for (final kind in defaultPriorityOrder) {
      if (kind != last && !order.contains(kind)) order.add(kind);
    }
    if (last != null && !order.contains(last)) order.add(last);
    return order;
  }

  String _finalizePriorityOrder(
    List<ScoreKind> order, {
    String? prefix,
    bool swapped = false,
  }) {
    answers.setPriorities(order);
    _firstPriority = null;
    _lastPriority = null;
    if (_said[LifeSourceKind.priority] case (final raw, _)) {
      _said[LifeSourceKind.priority] = (raw, describePriorities(order));
    }
    final parts = <String>[
      prefix ??
          (swapped
              ? '우선순위를 ${describePriorities(order)} 순서로 바꿨어요.'
              : '우선순위는 ${describePriorities(order)} 순서(비중 $priorityRankWeightsText)로 맞춰 둘게요.'),
      if (order.last == ScoreKind.housing &&
          (plan.level == RentLevel.short || plan.level == RentLevel.none))
        '주거비를 3순위로 두셔서 추천에 예산을 넘는 동네가 섞일 수 있어요.',
      if (!_notifiedCommuteCutoff) '희망 통근시간을 넘는 동은 순위와 상관없이 빠져요.',
    ];
    _notifiedCommuteCutoff = true;
    return parts.join(' ');
  }

  /// 앞 질문으로 돌아가 다시 물었을 때의 답.
  Future<void> _answerAgain(ChatReply reply, String text) async {
    final now = question!;
    final hasPriority =
        reply.priorities.isNotEmpty ||
        reply.lastPriority != null ||
        reply.prioritySwap != null;
    if (now != ChatQuestion.priority && reply.values.isEmpty) {
      return _say('어떤 답인지 알아듣지 못했어요. 한 번 더 말씀해 주시거나 ‘그대로 둘게요’를 눌러 주세요.');
    }
    if (now == ChatQuestion.priority && !hasPriority && !reply.priorityTie) {
      return _say('주거비, 통근, 생활 가운데 중요한 순서로 말씀해 주세요.');
    }
    final beforeWords = answerWords(now, answers);
    final beforeRows = _filledSnapshot();
    final planBefore = plan;
    _applyValues(reply, text);
    String? priorityNotice;
    if (now == ChatQuestion.priority || hasPriority) {
      final (pending, notice) = _applyPriorityFromTalk(
        reply,
        text,
        priorityAsked: now == ChatQuestion.priority,
      );
      priorityNotice = notice;
      if (pending) {
        _recordDiff(beforeRows);
        if (notice != null) {
          _say(notice, attachNoted: true);
        } else {
          _askNow(attachNoted: true);
        }
        return;
      }
    }
    await _refreshPlan();
    _recordDiff(beforeRows);
    _noteAll(reply);
    if (priorityNotice != null) {
      _say(priorityNotice, attachNoted: true);
      await _finishAskingAgain();
      return;
    }
    await _continueAfterChange(now, beforeWords, planBefore);
  }

  /// '보증금 500으로 바꿀게요', '통근시간 30분으로 바꿔 줘', '통근이랑 주거 순서 바꿔 줘'.
  Future<void> _changeEarlier(ChatReply reply, String text) async {
    final target = reply.target!;
    if (target == ChatQuestion.priority && reply.prioritySwap != null) {
      final beforeRows = _filledSnapshot();
      final (_, notice) = _applyPriorityFromTalk(
        reply,
        text,
        priorityAsked: false,
      );
      _recordDiff(beforeRows);
      if (notice != null) _say(notice, attachNoted: true);
      if (!questionsDone) {
        if (_isOpenTurn) {
          _isOpenTurn = false;
          _syncNextQuestions();
        }
        _askNow();
      }
      return;
    }
    final hasNewValue =
        reply.values.isNotEmpty ||
        reply.priorities.isNotEmpty ||
        reply.lastPriority != null;
    if (!hasNewValue) {
      if (_isOpenTurn) _isOpenTurn = false;
      return _goBackTo(target.index);
    }
    final beforeWords = answerWords(target, answers);
    final beforeRows = _filledSnapshot();
    final planBefore = plan;
    _applyValues(reply, text);
    if (target == ChatQuestion.priority) {
      final (_, notice) = _applyPriorityFromTalk(
        reply,
        text,
        priorityAsked: true,
      );
      await _refreshPlan();
      _recordDiff(beforeRows);
      if (notice != null) _say(notice, attachNoted: true);
      if (!questionsDone) {
        _syncNextQuestions();
        _askNow();
      }
      return;
    }
    await _refreshPlan();
    _recordDiff(beforeRows);
    _noteAll(reply);
    if (questionsDone) {
      _say(changedText(target, beforeWords, answers), attachNoted: true);
      return;
    }
    if (!isAskingAgain) {
      if (_isOpenTurn) _isOpenTurn = false;
      return _continueAfterChange(target, beforeWords, planBefore);
    }
    _say(changedText(target, beforeWords, answers), attachNoted: true);
    _askNow();
  }

  /// 앞의 답을 고친 뒤 이어 간다. 낼 수 있는 월세나 부족·충분이 달라졌는데
  /// 월세를 이미 정했으면 월세부터 다시 묻는다.
  Future<void> _continueAfterChange(
    ChatQuestion changed,
    Map<AnswerKey, String> before,
    RentPlan planBefore,
  ) async {
    _say(changedText(changed, before, answers), attachNoted: true);
    final rentStep = ChatQuestion.rent.index;
    final isEarlier = changed.index < rentStep;
    final moved =
        plan.maxRentWon != planBefore.maxRentWon ||
        plan.level != planBefore.level;
    if (isEarlier && moved && _conditionHandled(ConditionKey.rent)) {
      _moveTo(rentStep, returnTo: _returnTo ?? step);
      activeQuestions = const [ChatQuestion.rent];
      return _say(askText(ChatQuestion.rent, answers, plan));
    }
    final maxRent = plan.maxRentWon;
    if (isEarlier && maxRent != null && maxRent != planBefore.maxRentWon) {
      _say(maxRentLine(maxRent));
    }
    if (isAskingAgain) return _finishAskingAgain();
    rentMenu = null;
    await _advanceToNext();
  }

  Future<void> _finishAskingAgain() async {
    _returnTo = null;
    manual = false;
    rentMenu = null;
    _retries = 0;
    await _advanceToNext();
  }

  /// "저렴한 동네 위주로 볼게요": 최대 월세를 정하고 주거비 1순위는 우선순위 차례에 확인한다.
  Future<void> _chooseCheapArea() async {
    final maxRent = plan.maxRentWon!;
    final beforeRows = _filledSnapshot();
    answers
      ..conditions[ConditionKey.rent] = ConditionField(value: maxRent)
      ..saveMode = true;
    _firstPriority ??= ScoreKind.housing;
    _recordDiff(beforeRows);
    _say(
      '최대 월세를 ${formatManwon(maxRent)}으로 적어 둘게요. 우선순위를 정할 때 주거비를 1순위로 둘지도 함께 여쭤볼게요.',
      attachNoted: true,
    );
    await _advanceToNext();
  }

  void _applyValues(ChatReply reply, String text) {
    reply.values.forEach((key, value) => _set(key, value, confirmed: false));
    if (reply.values.containsKey(AnswerKey.destination)) {
      _said[LifeSourceKind.destination] = (
        text,
        _valueFor(LifeSourceKind.destination),
      );
    }
    if (reply.values.containsKey(AnswerKey.commute)) {
      _said[LifeSourceKind.commute] = (text, _valueFor(LifeSourceKind.commute));
    }
    if (reply.values.containsKey(AnswerKey.housing)) {
      _said[LifeSourceKind.housing] = (text, _valueFor(LifeSourceKind.housing));
    }
    if (reply.values.containsKey(AnswerKey.facilities)) {
      _said[LifeSourceKind.facilities] = (
        text,
        _valueFor(LifeSourceKind.facilities),
      );
    }
    if (text.length >= 6 && !_freeLifeTalks.contains(text)) {
      _freeLifeTalks.add(text);
    }
  }

  void _set(AnswerKey key, Object? value, {required bool confirmed}) {
    if (key.finance case final financeKey?) {
      answers.finance = answers.finance.withValue(financeKey, value as int?);
      if (value != null) {
        _deferredRequired.removeWhere((q) => q.keys.contains(key));
      }
    } else if (key.condition case final conditionKey?) {
      if (key == AnswerKey.rent && answers.saveMode) {
        answers.saveMode = false;
      }
      if (value != null) {
        _deferredRequired.removeWhere((q) => q.keys.contains(key));
      }
      answers.conditions[conditionKey] = ConditionField(
        value: value,
        confirmed: confirmed && value != null,
        unknown: value == null,
      );
    } else {
      answers.size = value as SizeRange?;
      if (value == null) _sizeSkipped = true;
    }
  }

  /// 다르게 받아들인 값은 바로 알려 준다.
  void _noteAll(ChatReply? reply) {
    final values = reply?.values ?? const {};
    if ((reply?.saidRoomByName ?? false) && answers.housing.isNotEmpty) {
      _say(
        '원룸은 집 크기를 뜻해서, 원룸이 많은 오피스텔·빌라·단독·다가구를 함께 골라 두었어요. 나중에 확인 카드에서 바꿀 수 있어요.',
      );
    }
    if (values.containsKey(AnswerKey.facilities) &&
        answers.facilities.contains(facilityWithoutData)) {
      _say('쇼핑 시설은 자료가 부족해요. 시설이 없는 것으로 계산하지 않을게요.');
    }
    if (values.containsKey(AnswerKey.size) ||
        values.containsKey(AnswerKey.housing)) {
      _noteSize(changedSize: values.containsKey(AnswerKey.size));
    }
    if (values.containsKey(AnswerKey.rent)) {
      final over = (answers.rentWon ?? 0) - (plan.maxRentWon ?? 0);
      if (plan.maxRentWon != null && answers.rentWon != null && over > 0) {
        _say(
          '${formatManwon(answers.rentWon)}은 낼 수 있는 월세보다 ${formatManwon(over)} 많아요. 말씀하신 대로 적어 두고, 확인 카드에서 다시 볼 수 있어요.',
        );
      }
    }
  }

  void _noteSize({required bool changedSize}) {
    if (!answers.hasSize) return;
    final housing = answers.housing;
    final size = sizeText(answers.size!);
    if (housing.length == 1 && housing.single == housingWithoutSize) {
      answers.size = SizeRange.any;
      _say('단독·다가구는 전용면적을 알 수 없어서 집 크기는 조건에 넣지 않을게요.');
    } else if (housing.contains(housingWithoutSize)) {
      _say('집 크기는 전용면적 ${withDirection(size)} 볼게요. 단독·다가구 거래는 면적 기준이 달라서 빠져요.');
    } else if (changedSize) {
      _say('집 크기는 전용면적 ${withDirection(size)} 볼게요.');
    }
  }

  Future<void> skipQuestion() async {
    if (busy) return;
    if (isAskingExtraLife) {
      messages.add(const ChatMessage.user('직접 유형을 고를게요.'));
      isAskingExtraLife = false;
      isChoosingLifeType = true;
      _say('마음대로 정하지 않고 10가지 생활유형을 모두 보여 드릴게요. 가까운 유형을 골라 주세요.');
      _changed();
      return;
    }
    if (questionsDone) return;
    if (isAskingAgain) return keepAnswer();
    if (_isOpenTurn) {
      _isOpenTurn = false;
      _syncNextQuestions();
    }
    final targets = manualQuestions;
    if (targets.isEmpty) return;
    final first = targets.first;
    final label = manual ? null : skipLabel(first);
    messages.add(ChatMessage.user(label ?? '이 항목은 나중에 입력할게요.'));
    await _work(
      job: () async {
        if (first == ChatQuestion.priority) {
          final (pending, notice) = _handlePrioritySkip();
          if (notice != null) _say(notice);
          if (pending) {
            activeQuestions = const [ChatQuestion.priority];
            return;
          }
          await _advanceToNext();
          return;
        }
        for (final q in targets) {
          if (isRequiredQuestion(q)) {
            _deferredRequired.add(q);
          } else {
            _markOptionalSkipped(q);
          }
        }
        final reqMsg = requiredLater(first.keys.firstOrNull);
        _say(reqMsg ?? _optionalSkipMessage(first, ReplyIntent.skip));
        await _advanceToNext();
      },
    );
  }

  Future<void> keepAnswer() async {
    if (!isAskingAgain || busy) return;
    messages.add(const ChatMessage.user('그대로 둘게요.'));
    await _work(job: _finishAskingAgain);
  }

  void goToPreviousQuestion({bool fromChat = false}) {
    if (questionsDone || busy) return;
    if (_isOpenTurn || (_questionHistory.isEmpty && step < 1)) {
      if (fromChat) {
        _say('첫 질문이라 더 돌아갈 곳이 없어요.');
        if (_isOpenTurn) {
          _say(firstOpenPrompt);
        } else {
          _askNow();
        }
      }
      return;
    }
    if (!fromChat) {
      messages.add(const ChatMessage.user('이전 질문으로 돌아갈게요.'));
    }
    ChatQuestion? prev;
    while (_questionHistory.isNotEmpty) {
      final candidate = _questionHistory.removeLast();
      if (candidate != question) {
        prev = candidate;
        break;
      }
    }
    final target = prev?.index ?? (step > 0 ? step - 1 : 0);
    _goBackTo(target);
    if (!fromChat) notifyListeners();
  }

  void openManual() {
    if (questionsDone || manual || busy) return;
    if (_isOpenTurn) {
      _isOpenTurn = false;
      _syncNextQuestions();
    }
    manual = true;
    _say('직접 입력해도 괜찮아요. 알고 계신 내용만 적어 주세요.');
    notifyListeners();
  }

  void closeManual() {
    manual = false;
    notifyListeners();
  }

  /// 직접 입력 카드를 냈을 때. 적지 않은 선택 칸은 비워 두고, 필수 칸이 비었으면 확인 카드에서 받는다.
  Future<void> submitManual(
    Map<AnswerKey, Object?> values, {
    List<ScoreKind>? priorities,
  }) async {
    if (questionsDone || busy) return;
    final targets = manualQuestions;
    if (targets.isEmpty) return;
    final primary = targets.first;
    final beforeWords = answerWords(primary, answers);
    final beforeRows = _filledSnapshot();
    final planBefore = plan;

    final anyProvided =
        values.values.any((v) => v != null) ||
        (targets.contains(ChatQuestion.priority) && priorities != null);
    values.forEach((key, value) {
      if (value != null) {
        _set(key, value, confirmed: true);
      } else {
        final owner = _questions.firstWhere((q) => q.keys.contains(key));
        if (isRequiredQuestion(owner)) {
          if (!anyProvided) _deferredRequired.add(owner);
        } else {
          _set(key, null, confirmed: false);
        }
      }
    });
    String? priorityNotice;
    if (targets.contains(ChatQuestion.priority) &&
        priorities != null &&
        priorities.length == ScoreKind.values.length) {
      priorityNotice = _finalizePriorityOrder(priorities);
    }
    messages.add(const ChatMessage.user('직접 입력한 조건으로 계속할게요.'));
    await _work(
      job: () async {
        _isOpenTurn = false;
        await _refreshPlan();
        _recordDiff(beforeRows);
        _noteAll(null);
        if (priorityNotice != null) _say(priorityNotice, attachNoted: true);
        if (isAskingAgain) {
          await _continueAfterChange(primary, beforeWords, planBefore);
        } else {
          manual = false;
          await _advanceToNext(attachNoted: priorityNotice == null);
        }
      },
    );
  }

  void _goBackTo(int target) {
    _moveTo(target, returnTo: _returnTo ?? step);
    activeQuestions = [_questions[target]];
    _askNow();
  }

  void _moveTo(int target, {int? returnTo}) {
    step = target;
    _returnTo = returnTo;
    manual = false;
    rentMenu = null;
    _retries = 0;
  }

  Future<void> _advanceToNext({String? echo, bool attachNoted = false}) async {
    manual = false;
    rentMenu = null;
    _retries = 0;
    _syncNextQuestions();
    if (questionsDone) {
      if (echo != null && echo.isNotEmpty) {
        _say(echo, attachNoted: attachNoted);
      }
      await _openReview();
    } else {
      _askNow(echo: echo, attachNoted: attachNoted);
    }
  }

  void _askNow({String? echo, bool attachNoted = false}) {
    if (questionsDone) return;
    if (isAskingAgain && activeQuestions.isNotEmpty) {
      _say(
        askAgainText(activeQuestions.first, answers, plan),
        attachNoted: attachNoted,
      );
      return;
    }
    _say(
      askBundleText(
        activeQuestions,
        answers,
        plan,
        firstPriority: _firstPriority,
        lastPriority: _lastPriority,
        echo: echo,
      ),
      attachNoted: attachNoted,
    );
  }

  /// 질문이 끝나면 먼저 확인 카드를 연다. 생활유형 분류는 확인 카드를 확인한 뒤에 한다.
  Future<void> _openReview() async {
    if (!answers.hasPriorities) {
      final last = lastWeights;
      if (isMember && last != null && last.priorities.length == 3) {
        last.applyTo(answers);
      } else {
        answers.setPriorities(defaultPriorityOrder);
      }
    }
    _say(
      '이야기해 주신 내용을 아래 카드에 모았어요. 잘못 알아들은 값은 고치고, 예산과 우선순위도 함께 확인해 주세요.',
      attachNoted: _pendingNotedLine != null,
    );
  }

  void _say(String text, {MessageAction? action, bool attachNoted = false}) {
    final noted = attachNoted ? _pendingNotedLine : null;
    if (attachNoted) _pendingNotedLine = null;
    messages.add(ChatMessage.bot(text, action: action, notedLine: noted));
  }

  // ------------------------------------------------------------ 확인 카드 --

  /// 확인 카드에서 조건 한 칸을 고쳤을 때. null이면 비운 것이다.
  void setCondition(ConditionKey key, Object? value) {
    answers.conditions[key] = value == null
        ? const ConditionField(deleted: true)
        : ConditionField(value: value, confirmed: true);
    _changed();
    _refreshPlan().then((_) => _notify());
  }

  void setDepositMin(int? won) {
    answers.depositMinWon = won;
    _changed();
  }

  void setSize(SizeRange size) {
    answers.size = size;
    _changed();
    _refreshPlan().then((_) => _notify());
  }

  void setFinance(FinanceInput input) {
    answers.finance = input;
    _changed();
    _refreshPlan().then((_) => _notify());
  }

  void showFinance() {
    financeShown = true;
    _changed();
  }

  /// 확인 카드에서 우선순위 순서를 바꿨을 때.
  Future<void> setPriorities(List<ScoreKind> order) async {
    answers.setPriorities(order);
    _changed();
  }

  /// 확인 카드에서 한 항목을 위(-1)나 아래(+1)로 한 칸 옮긴다.
  Future<void> movePriority(int index, int delta) async {
    final nextIndex = index + delta;
    final current = [...answers.effectivePriorities];
    if (index < 0 ||
        index >= current.length ||
        nextIndex < 0 ||
        nextIndex >= current.length) {
      return;
    }
    final moved = current.removeAt(index);
    current.insert(nextIndex, moved);
    await setPriorities(current);
  }

  bool get usesLastWeights =>
      isMember && !isEditing && (lastWeights?.isUsedBy(answers) ?? false);

  Future<void> applyLastWeights() async {
    lastWeights?.applyTo(answers);
    _changed();
  }

  Future<void> dropLastWeights() async {
    await setPriorities(defaultPriorityOrder);
  }

  ReviewProblem? get reviewProblem {
    final size = answers.size ?? SizeRange.any;
    if (answers.destination == null) return ReviewProblem.place;
    if (answers.commuteMinutes == null) return ReviewProblem.commute;
    if (answers.finance[FinanceKey.income] == null) return ReviewProblem.income;
    if (answers.finance[FinanceKey.expenses] == null) {
      return ReviewProblem.expenses;
    }
    if (answers.finance[FinanceKey.savingGoal] == null) {
      return ReviewProblem.savingGoal;
    }
    if ((answers.depositMinWon ?? 0) >
        (answers.depositWon ?? double.infinity)) {
      return ReviewProblem.depositRange;
    }
    if ((size.min ?? 0) > (size.max ?? double.infinity)) {
      return ReviewProblem.sizeRange;
    }
    if (!size.isAny &&
        listEquals(answers.housing, const [housingWithoutSize])) {
      return ReviewProblem.sizeWithHouse;
    }
    return null;
  }

  /// 결과를 본 뒤 같은 카드로 돌아온다.
  void startEditing() {
    if (phase != RecommendPhase.ready || isEditing) return;
    _beforeEdit = answers.copy();
    isChoosingLifeType = false;
    isAskingExtraLife = false;
    notifyListeners();
  }

  /// "바꾸지 않고 결과 보기".
  void cancelEditing() {
    if (!isEditing) return;
    answers = _beforeEdit!;
    _beforeEdit = null;
    notifyListeners();
    _refreshPlan().then((_) => _notify());
  }

  /// 결과를 본 뒤 바꾼 것의 이름. 다시 추천받기 버튼 옆에 보여 준다.
  List<String> get changedItems {
    final before = _beforeEdit;
    if (before == null) return const [];
    bool same(Object? a, Object? b) => '$a' == '$b';
    return [
      for (final key in ConditionKey.values)
        if (!same(before.field(key).value, answers.field(key).value) ||
            (key == ConditionKey.deposit &&
                before.depositMinWon != answers.depositMinWon))
          key.label,
      if ((before.size ?? SizeRange.any) != (answers.size ?? SizeRange.any))
        '전용면적',
      if (!same(before.finance.values, answers.finance.values)) '독립 예산',
      if (!listEquals(
            before.effectivePriorities,
            answers.effectivePriorities,
          ) ||
          before.weights != answers.weights)
        '우선순위',
      if (before.lifeType != answers.lifeType) '생활유형',
    ];
  }

  Future<void> _refreshAll() async {
    await _refreshPlan();
    if (isChoosingLifeType || answers.lifeType != null) {
      await _refreshLife();
    }
    _notify();
  }

  Future<void> _refreshPlan() async {
    final generation = ++_planGeneration;
    final input = answers.finance;
    final request = answers.request;
    try {
      final (nextPlan, summary) = await (
        _repositories.plan.compareRent(input, request),
        _repositories.plan.calculateFinance(input, request),
      ).wait;
      if (generation != _planGeneration) return;
      plan = nextPlan;
      financeSummary = summary;
    } on Object {
      if (generation != _planGeneration) return;
      plan = RentPlan.unknown;
      financeSummary = null;
    }
  }

  // ------------------------------------------------------------ 생활유형 --

  String _valueFor(LifeSourceKind kind) => switch (kind) {
    LifeSourceKind.destination => answerWord(AnswerKey.destination, answers),
    LifeSourceKind.commute => answerWord(AnswerKey.commute, answers),
    LifeSourceKind.housing => answerWord(AnswerKey.housing, answers),
    LifeSourceKind.facilities => answerWord(AnswerKey.facilities, answers),
    LifeSourceKind.priority =>
      answers.hasPriorities ? describePriorities(answers.priorities) : '',
    LifeSourceKind.note => '',
  };

  List<LifeSource> get _lifeSources => [
    for (final kind in const [
      LifeSourceKind.destination,
      LifeSourceKind.commute,
      LifeSourceKind.housing,
      LifeSourceKind.facilities,
    ])
      // 그 뒤에 고친 조건이면 옛 문장으로 유형을 읽지 않는다.
      if (_said[kind] case (final text, final value)
          when value == _valueFor(kind) && value.isNotEmpty)
        LifeSource(kind, text)
      else if (kind == LifeSourceKind.facilities &&
          answers.facilities.isNotEmpty)
        LifeSource(kind, answers.facilities.join(', ')),
    if (_said[LifeSourceKind.priority] case (final text, _)
        when text.isNotEmpty)
      LifeSource(LifeSourceKind.priority, text)
    else if (answers.hasPriorities)
      LifeSource(
        LifeSourceKind.priority,
        describePriorities(answers.priorities),
      ),
    for (final talk in _freeLifeTalks)
      if (!_said.values.any((pair) => pair.$1 == talk))
        LifeSource(LifeSourceKind.facilities, talk),
    if (lifeNote.isNotEmpty) LifeSource(LifeSourceKind.note, lifeNote),
  ];

  Future<void> _refreshLife() async {
    if (!questionsDone) return;
    final generation = ++_lifeGeneration;
    final sources = _lifeSources;
    final key = [for (final s in sources) '${s.kind.name}:${s.text}'].join('|');
    if (key == _lifeSourceKey) return;
    try {
      final reading = await _repositories.chat.readLifeType(sources);
      if (generation != _lifeGeneration) return;
      if (_lifeSourceKey != null && answers.lifeType != null) {
        lifeSourcesChanged = true;
      }
      _lifeSourceKey = key;
      lifeReading = reading;
    } on DataException {
      // 유형을 읽지 못하면 직접 10가지 유형을 고를 수 있게 둔다.
    }
  }

  /// 지금 카드에 보여 줄 단일 유형. 사용자가 직접 고른 유형이 먼저다.
  LifeType? get shownLifeType => answers.lifeType ?? lifeReading.type;

  /// 생활유형 창에서 생활 선호를 덧붙여 다시 분류할 때.
  Future<void> setLifeNote(String text) async {
    lifeNote = text;
    _lifeSourceKey = null;
    await _refreshLife();
    _notify();
  }

  /// 생활유형 확인 단계에서 다시 조건 확인 카드로 돌아간다.
  void backToReviewFromLifeType() {
    if (!isChoosingLifeType && !isAskingExtraLife) return;
    isChoosingLifeType = false;
    isAskingExtraLife = false;
    notifyListeners();
  }

  /// 유형을 고른다. 이미 결과가 나온 뒤 다른 유형으로 바꾸면 옛 결과를 새 유형 결과처럼
  /// 보여 주지 않고 다시 추천받도록 확인 카드로 전환한다.
  LifeTypeEffect setLifeType(LifeType type, {bool byHand = false}) {
    final before = _filledSnapshot();
    lifeSourcesChanged = false;
    lifePickedByHand = byHand;
    final changed = answers.lifeType != type;
    final showsResult = phase == RecommendPhase.ready && !isEditing;
    if (changed && showsResult) {
      _beforeEdit = answers.copy();
    }
    answers.lifeType = type;
    _recordDiff(before);
    _changed();
    return !changed
        ? LifeTypeEffect.same
        : showsResult
        ? LifeTypeEffect.editing
        : LifeTypeEffect.review;
  }

  /// 생활유형 카드의 '이 유형으로 추천받기' 버튼. 유형을 확정한 뒤에만 추천을 계산한다.
  Future<void> confirmLifeTypeAndRecommend([LifeType? chosen]) async {
    if (phase == RecommendPhase.loading || busy) return;
    final target = chosen ?? shownLifeType;
    if (target == null) return;
    final before = _filledSnapshot();
    answers.lifeType = target;
    lifeSourcesChanged = false;
    isChoosingLifeType = false;
    isAskingExtraLife = false;
    _recordDiff(before);
    await _startConfirmedRecommendation();
  }

  // ---------------------------------------------------------------- 추천 --

  /// 확인 카드의 버튼.
  /// 아직 생활유형을 확인하지 않았으면 먼저 생활 이야기를 살펴보고 유형 확인 단계로 가고,
  /// 이미 유형을 확인한 상태(예: 결과 뒤 조건 수정)면 바로 추천을 계산한다.
  Future<void> submitReview() async {
    if (phase == RecommendPhase.loading || busy || reviewProblem != null) {
      return;
    }
    if (!answers.hasPriorities) {
      answers.setPriorities(defaultPriorityOrder);
    }
    for (final key in ConditionKey.values) {
      final value = answers.field(key).value;
      if (value != null) {
        answers.conditions[key] = ConditionField(value: value, confirmed: true);
      }
    }

    if (answers.lifeType == null) {
      await _classifyLifeAfterReview();
      return;
    }

    await _startConfirmedRecommendation();
  }

  Future<void> _classifyLifeAfterReview() async {
    await _work(
      bigThinking: true,
      label: '생활 이야기를 살펴보고 있어요',
      job: () async {
        _lifeSourceKey = null;
        await _refreshLife();
        if (lifeReading.type != null) {
          isChoosingLifeType = true;
          isAskingExtraLife = false;
          _say('이야기해 주신 생활 모습을 바탕으로 생활유형을 정리했어요. 아래 카드에서 확인하고 추천을 시작해 주세요.');
          return;
        }
        if (!_askedExtraLife) {
          _askedExtraLife = true;
          isAskingExtraLife = true;
          isChoosingLifeType = false;
          _say(
            '생활유형을 정하기에는 아직 생활 이야기가 조금 부족해요. 평소 쉬는 날 자주 가는 곳이나 집 근처에서 하고 싶은 일상을 한 줄만 더 들려주실래요?',
          );
          return;
        }
        isAskingExtraLife = false;
        isChoosingLifeType = true;
        _say('말씀만으로는 한 가지 유형으로 단정하기 어려워요. 마음대로 정하지 않고 10가지 유형을 모두 보여 드릴게요.');
      },
    );
  }

  Future<void> _startConfirmedRecommendation() async {
    lifeTypeChanged = isEditing && _beforeEdit!.lifeType != answers.lifeType;
    previousRanks = isEditing
        ? {
            for (final region in result!.ranked)
              region.admCode: region.overallRank,
          }
        : null;
    _beforeEdit = null;
    _keepsOffAccount = false;
    wholeSeoul = false;
    if (isMember) {
      final settings = lastWeights = WeightSettings.of(answers);
      await _repositories.records.saveWeights(settings);
    }
    await _recommend();
  }

  Future<void> retry() => _recommend();

  /// 추천에 실패한 뒤 "조건 고치기".
  void backToReview() {
    phase = RecommendPhase.idle;
    isChoosingLifeType = false;
    notifyListeners();
  }

  Future<void> _recommend({String? reason}) async {
    if (phase == RecommendPhase.loading) return;
    final generation = ++_generation;
    phase = RecommendPhase.loading;
    stage = RecommendStage.loadRegions;
    loadingReason = reason;
    failureMessage = null;
    final watch = Stopwatch()..start();
    _changed();
    try {
      final next = await _repositories.recommendation.recommend(
        answers.request,
        answers.weights,
        onStage: (value) {
          if (generation != _generation) return;
          stage = value;
          _notify();
        },
      );
      if (generation != _generation) return;
      final elapsed = watch.elapsed;
      if (minThinking > elapsed) {
        await Future<void>.delayed(minThinking - elapsed);
      }
      if (generation != _generation) return;
      result = next;
      phase = RecommendPhase.ready;
      await _record();
    } on DataException catch (error) {
      if (generation != _generation) return;
      result = null;
      failureMessage = error.message;
      phase = RecommendPhase.failed;
    }
    _changed();
  }

  void toggleOnlyEligible() {
    onlyEligible = !onlyEligible;
    notifyListeners();
    _record();
  }

  void showWholeSeoul(bool value) {
    wholeSeoul = value;
    notifyListeners();
    _record();
  }

  // ---------------------------------------------------------------- 결과 --

  List<RecommendedRegion> _inDistricts() => result == null
      ? const []
      : result!.top(
          onlyEligible: onlyEligible,
          districts: answers.districts,
          count: result!.ranked.length,
        );

  /// 고른 지역에 남는 동이 하나도 없으면 서울 전체를 보여 준다(결정 16번).
  bool get chosenAreaIsEmpty => _inDistricts().isEmpty;
  bool get showsChosenArea =>
      answers.districts.isNotEmpty && !wholeSeoul && !chosenAreaIsEmpty;

  /// 지금 보는 범위의 순위 전체. 구를 몇 개 고르든 합쳐서 순위를 매긴다.
  List<RecommendedRegion> get rankedRegions => showsChosenArea
      ? _inDistricts()
      : result?.top(onlyEligible: onlyEligible, count: result!.ranked.length) ??
            const [];

  /// 카드로 보여 줄 세 곳.
  List<RecommendedRegion> get visibleRegions => rankedRegions.take(3).toList();

  /// 지금 보는 범위 안의 순위를 부르는 말.
  String rankText(int rank) => showsChosenArea ? '고른 지역 $rank위' : '$rank위';

  /// 추천한 곳 가운데 통근이 가장 긴 곳보다 통근이 짧은데도 순위가 낮은 동.
  List<(int rank, RecommendedRegion region)> get shorterRegions {
    double? minutes(RecommendedRegion region) =>
        region.detail?.commute.averageMinutes;
    final longest = visibleRegions
        .map((region) => minutes(region) ?? 0)
        .fold(0.0, math.max);
    return [
      for (final (index, region) in rankedRegions.indexed.skip(3))
        if ((minutes(region) ?? longest) < longest) (index + 1, region),
    ]..sort((a, b) {
      final byTime = minutes(a.$2)!.compareTo(minutes(b.$2)!);
      return byTime != 0 ? byTime : a.$1.compareTo(b.$1);
    });
  }

  /// 지금 보는 범위에 드는 동만 남긴 결과. 고른 지역만 볼 때 지도에 쓴다.
  RecommendationResult get resultInScope => RecommendationResult(
    id: result!.id,
    ranked: _inScope(result!.ranked),
    excluded: excludedRegions,
    unverified: unverifiedRegions,
    usesFixtureData: result!.usesFixtureData,
  );

  List<RecommendedRegion> _inScope(List<RecommendedRegion>? regions) => [
    for (final region in regions ?? const <RecommendedRegion>[])
      if (!showsChosenArea || answers.districts.contains(region.district))
        region,
  ];

  List<RecommendedRegion> get excludedRegions => _inScope(result?.excluded);
  List<RecommendedRegion> get unverifiedRegions => _inScope(result?.unverified);

  /// 희망 시간을 얼마로 늘리면 몇 곳이 더 나오는지. 없으면 null이다.
  (int minutes, int count)? get widerCommute {
    final limit = answers.commuteMinutes ?? 0;
    final pool = [
      for (final region in excludedRegions)
        if (region.detail case final detail?
            when !onlyEligible || detail.matchingTrades >= 10)
          detail.commute.averageMinutes ?? double.infinity,
    ];
    for (final minutes in commuteOptions) {
      final count = pool.where((time) => time <= minutes).length;
      if (minutes > limit && count > 0) return (minutes, count);
    }
    return null;
  }

  // ---------------------------------------------------------------- 회원 --

  /// 로그인을 마쳤을 때. [keepsConditions]는 지금 조건과 예산을 계정으로 옮길지다.
  /// 비회원 때 본 결과는 옮기지 않고 같은 조건으로 다시 계산한다(결정 17번).
  Future<void> onSignedIn({required bool keepsConditions}) async {
    _guestSession.takeFound();
    await _guestSession.clear();
    await _loadMemberData();
    _keepsOffAccount = !keepsConditions;
    if (keepsConditions) {
      answers.finance = answers.finance.forAccount;
      _beforeEdit?.finance = _beforeEdit!.finance.forAccount;
      await _refreshPlan();
    }
    if (phase == RecommendPhase.ready && !isEditing) {
      await _recommend(reason: '같은 조건으로 다시 계산하고 있어요');
    }
    _notify();
  }

  Future<void> _loadMemberData() async {
    try {
      final (recents, last) = await (
        _repositories.records.recents(),
        _repositories.records.lastWeights(),
      ).wait;
      _recents = recents;
      lastWeights = last;
    } on Object {
      _recents = const [];
      lastWeights = null;
    }
  }

  /// 로그아웃하면 이 화면에 남은 회원의 값도 함께 지운다.
  Future<void> onSignedOut() async {
    _recents = const [];
    lastWeights = null;
    await startOver();
  }

  /// 지금 보고 있는 추천 한 건. 보여 줄 동네가 없으면 null이다.
  PastRecommendation? get current {
    final now = result;
    final shown = visibleRegions;
    if (now == null || shown.isEmpty) return null;
    return PastRecommendation(
      id: now.id,
      madeAt: _madeAt[now.id] ??= DateTime.now(),
      answers: answers.copy(),
      result: now,
      shown: shown,
      onlyEligible: onlyEligible,
    );
  }

  /// 보고 있는 추천을 최근 추천에 남긴다. 보는 범위를 바꾸면 그 모습으로 고친다.
  Future<void> _record() async {
    final now = current;
    if (!isMember || _keepsOffAccount || now == null) return;
    try {
      await _repositories.records.save(now);
      _recents = await _repositories.records.recents();
      _notify();
    } on DataException {
      // 기록하지 못해도 보고 있는 결과는 그대로 쓴다.
    }
  }

  final Map<String, DateTime> _madeAt = {};

  /// 고정이 이미 가득 찼으면 false를 준다.
  Future<bool> pinRecent(PastRecommendation item) async {
    final done = await _repositories.records.setPinned(
      item.id,
      pinned: !item.isPinned,
    );
    _recents = await _repositories.records.recents();
    _notify();
    return done;
  }

  Future<void> deleteRecent(PastRecommendation item) async {
    await _repositories.records.delete(item.id);
    _recents = await _repositories.records.recents();
    _notify();
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _labExpiry?.cancel();
    _disposed = true;
    super.dispose();
  }
}
