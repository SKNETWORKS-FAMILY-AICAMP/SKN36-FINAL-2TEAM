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
import 'chat_texts.dart';
import '../../widgets/private_input.dart';

/// 말풍선 아래에 함께 보여 줄 버튼.
enum MessageAction { goAssistant, openPastList }

class ChatMessage {
  const ChatMessage.bot(this.text, {this.action}) : fromUser = false;
  const ChatMessage.user(this.text) : fromUser = true, action = null;

  final String text;
  final bool fromUser;
  final MessageAction? action;
}

enum RecommendPhase { idle, loading, ready, failed }

/// 확인 카드를 낼 수 없는 이유. 화면은 해당하는 칸으로 옮겨 준다.
enum ReviewProblem {
  place('출근하는 곳을 골라 주세요. 없으면 통근시간을 계산할 수 없어요.'),
  commute('희망 통근시간을 골라 주세요. 시간이 없으면 통근 점수를 계산할 수 없어요.'),
  income('한 달 실수령액을 적어 주세요. 낼 수 있는 월세를 계산할 때 필요해요.'),
  savingGoal('매달 저축할 돈을 적어 주세요. 저축하지 않으면 0을 적으면 돼요.'),
  depositRange('최소 보증금이 최대 보증금보다 커요. 다시 적어 주세요.'),
  sizeRange('전용면적 최소가 최대보다 커요. 다시 적어 주세요.'),
  sizeWithHouse('단독·다가구는 전용면적을 알 수 없어요. 전용면적을 비우거나 다른 집 종류를 함께 골라 주세요.'),
  lifeAllOff('생활 세부에서 하나 이상은 ‘보통’이나 ‘중요해요’로 골라 주세요.');

  const ReviewProblem(this.message);
  final String message;
}

/// 생활유형을 정했을 때 생활 분류의 단계가 달라졌는지.
enum LifeTypeEffect { same, review, editing }

/// 추천 챗봇의 상태: 질문 11개 → 확인 카드 한 장 → 추천 결과.
///
/// 비회원의 대화는 이 객체 안에만 있다. 정한 값과 추천 결과만
/// [GuestSession]이 사용자 기기에 최대 1시간 보관한다(결정 24번).
class RecommendChatController extends ChangeNotifier {
  RecommendChatController(this._repositories, this._guestSession);

  final AppRepositories _repositories;
  final GuestSession _guestSession;
  bool _disposed = false;

  // ---- 대화 ----
  final List<ChatMessage> messages = [];
  bool busy = false;

  /// 챗봇 대신 직접 적는 카드를 보여 주는 중인지.
  bool manual = false;
  RentMenu? rentMenu;
  bool _started = false;
  int _retries = 0;

  /// 지금 묻는 질문의 순서. [ChatQuestion.values]의 길이와 같으면 질문이 끝난 것이다.
  int step = 0;

  /// 앞 질문으로 돌아가 다시 묻는 중이면, 답한 뒤 돌아올 질문의 순서.
  int? _returnTo;

  // ---- 정한 값 ----
  Answers answers = Answers();
  RentPlan plan = RentPlan.unknown;
  FinanceSummary? financeSummary;
  bool financeShown = false;

  /// 결과를 본 뒤 고치는 중이면, 고치기 전의 값.
  Answers? _beforeEdit;
  (ScoreKind, Weights)? _weightBase;
  WeightSuggestion suggestion = const WeightSuggestion(Weights.standard);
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

  // ---- 생활유형 ----
  LifeReading lifeReading = const LifeReading();
  String lifeNote = '';
  bool lifePostponed = false;
  bool lifeSourcesChanged = false;
  bool lifePickedByHand = false;
  final Map<LifeSourceKind, (String, String)> _said = {};
  String? _lifeSourceKey;

  /// 계산을 시작한 순서. 늦게 끝난 옛 계산이 새 값을 덮어쓰지 못하게 한다.
  int _generation = 0;
  int _planGeneration = 0;
  int _lifeGeneration = 0;

  static const _questions = ChatQuestion.values;

  ChatQuestion? get question => questionsDone ? null : _questions[step];
  bool get questionsDone => step >= _questions.length;
  bool get isAskingAgain => _returnTo != null;
  bool get isEditing => _beforeEdit != null;
  bool get isMember => _repositories.auth.member != null;

  /// 가짜 추천처럼 계산 단계를 알려 주는지. 서버 추천은 false다.
  bool get reportsRecommendStages => _repositories.recommendation.reportsStages;

  /// 질문이 끝나고 결과가 나오기 전이거나, 결과를 본 뒤 고치는 중.
  bool get isReviewing =>
      questionsDone && (isEditing || phase == RecommendPhase.idle);

  /// 지난 내용을 이어서 할지 먼저 물어야 하는지. 고르기 전에는 다른 일을 하지 않는다.
  bool get asksToResume => _guestSession.hasFound;
  bool get keepsOnDevice => _guestSession.isAvailable;

  /// 새로 시작하거나 지난 조건을 불러오면 지워지는 내용이 있는지.
  bool get hasProgress => step > 0 || answers.hasAnyCondition || asksToResume;

  double get progress => !questionsDone
      ? step / (_questions.length + 1)
      : isReviewing
      ? .91
      : 1;

  String get progressLabel => switch (question) {
    final now? =>
      '${now.part} ${step + 1} / ${_questions.length}${isAskingAgain ? ' · 다시 고르기' : ''}',
    null when isReviewing => '조건·예산·비중 확인',
    null when phase == RecommendPhase.failed => '추천을 끝내지 못했어요',
    null => '추천 결과',
  };

  List<String> get examples => switch (question) {
    final now? => answerExamples(now, plan, rentMenu),
    null => const [],
  };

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

  // ------------------------------------------------------------ 시작과 끝 --

  /// 처음 들어왔을 때 한 번만 인사한다.
  Future<void> start() async {
    if (_started || asksToResume) return;
    _started = true;
    _say(greeting);
    _askNow();
    notifyListeners();
  }

  /// 랜딩에서 고른 말로 시작한다. 그래도 형편부터 묻고, 들은 값은 그 질문에서 쓴다.
  Future<void> startWith(ConditionKey key, Object value) async {
    if (asksToResume) return;
    await start();
    if (questionsDone || busy) return;
    answers.conditions[key] = ConditionField(value: value);
    final word = describeCondition(key, answers);
    messages
      ..add(
        ChatMessage.user(
          key == ConditionKey.destination
              ? '${withDirection(word)} 출근해요'
              : '월세 ${withDirection(word)} 시작하고 싶어요',
        ),
      )
      ..add(
        ChatMessage.bot(
          key == ConditionKey.destination
              ? '출근하는 곳을 ${withDirection(word)} 적어 두었어요. 부담 없는 월세부터 차근차근 알아볼게요.'
              : '월세 ${withDirection(word)} 적어 두었어요. 낼 수 있는 월세를 계산한 뒤 다시 여쭤볼게요.',
        ),
      );
    await _refreshPlan();
    _askNow();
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
    answers = found.answers;
    financeShown = found.financeShown;
    step = math.min(found.step, _questions.length);
    result = found.result;
    if (result != null) phase = RecommendPhase.ready;
    await _refreshPlan();
    await _refreshSuggestion();
    final known = [
      for (final key in ConditionKey.values)
        if (answers.field(key).hasValue)
          '${key.label} ${describeCondition(key, answers)}',
      if (plan.maxRentWon case final maxRent?)
        '낼 수 있는 월세 ${formatManwon(maxRent)}',
    ];
    _say(
      '이전에 입력한 조건을 불러왔어요. ${known.isEmpty ? '아직 채운 조건은 없어요.' : known.join(' · ')}',
    );
    if (!questionsDone) {
      _askNow();
    } else if (result == null) {
      _say('아래 확인 카드에서 이어서 확인해 주세요.');
    }
    await _refreshLife();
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
    suggestion = const WeightSuggestion(Weights.standard);
    _started = false;
    _moveTo(0);
    _beforeEdit = null;
    _weightBase = null;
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
    lifePostponed = false;
    lifeSourcesChanged = false;
    lifePickedByHand = false;
    _said.clear();
    _lifeSourceKey = null;
  }

  /// 지난 추천의 조건을 확인 카드에 채운다. 바로 계산하지 않는다.
  void reuse(PastRecommendation item) {
    _guestSession.takeFound();
    _reset();
    _started = true;
    step = _questions.length;
    answers = item.answers.copy();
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
    if (step == 0 && !answers.hasAnyCondition) return;
    _guestSession.save(
      GuestSnapshot(
        answers: answers.copy(),
        step: _returnTo ?? step,
        financeShown: financeShown,
        result: phase == RecommendPhase.ready ? result : null,
      ),
    );
  }

  // ---------------------------------------------------------------- 대화 --

  /// 답변을 보낸다. 개인정보로 보이면 대화에 남기지 않고 false를 돌려준다.
  Future<bool> send(String raw) async {
    final text = raw.trim();
    if (text.isEmpty || busy || asksToResume) return true;
    if (looksPrivate(text)) return false;
    messages.add(ChatMessage.user(text));
    await _work(() async {
      final reply = await _repositories.chat.interpret(
        text,
        TalkContext(
          question: question,
          askingAgain: isAskingAgain,
          rentLevel: question == ChatQuestion.rent ? plan.level : null,
        ),
      );
      await _handleReply(reply, text);
    });
    return true;
  }

  /// 답을 준비하는 동안 다른 입력을 막는다. 챗봇이 답하지 못하면 직접 입력 카드를 연다.
  Future<void> _work(Future<void> Function() job) async {
    busy = true;
    notifyListeners();
    try {
      await job();
    } on DataException {
      manual = !questionsDone;
      _say(
        manual
            ? '지금은 AI가 답하지 못했어요. 직접 입력하기 카드로 끝까지 진행할 수 있어요.'
            : isReviewing
            ? '지금은 AI가 답하지 못했어요. 아래 확인 카드에서 직접 고치며 계속할 수 있어요.'
            : '지금은 AI가 답하지 못했어요. 추천 결과는 그대로 볼 수 있어요.',
      );
    } finally {
      busy = false;
      _changed();
    }
  }

  Future<void> _handleReply(ChatReply reply, String text) async {
    switch (reply.intent) {
      case ReplyIntent.refused:
        return _say('그 요청은 도와드릴 수 없어요. 동네를 찾는 이야기를 이어 갈게요.');
      case ReplyIntent.unsupportedSearch:
        return _say('매물 찾기는 하지 않아요. 추천받은 동네를 직방이나 다방에서 검색해 보세요.');
      case ReplyIntent.assistantTopic:
        return _say(
          '그 이야기는 도우미 챗봇이 도와드릴 수 있어요. 옮겨 드릴까요?',
          action: MessageAction.goAssistant,
        );
      case ReplyIntent.pastConditions:
        if (pastChoices.isNotEmpty) {
          return _say(
            '지난 추천에서 불러올 조건을 골라 주세요.',
            action: MessageAction.openPastList,
          );
        }
        _say(isMember ? '불러올 지난 추천이 아직 없어요.' : '지난 조건은 로그인한 회원만 불러올 수 있어요.');
        if (!questionsDone && !manual) _askNow();
        return;
      default:
        break;
    }
    if (manual) {
      return _say('아래 직접 입력하기 카드에서 확인하고 계속해 주세요.');
    }
    final now = question;
    if (now == null) {
      return _say(
        isReviewing
            ? '고칠 내용은 아래 확인 카드에 직접 적어 주세요. 다 보셨으면 카드 맨 아래 버튼을 눌러 주세요.'
            : '조건이나 비중은 결과 위의 ‘조건·비중 바꾸기’에서 고칠 수 있어요.',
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
        await _nextQuestion();
      case ReplyIntent.back:
        if (step > 0) {
          _goBackTo(step - 1);
        } else {
          _say('첫 질문이라 더 돌아갈 곳이 없어요.');
          _askNow();
        }
      case ReplyIntent.changeLater:
        _say('관심 동네와 나이대는 질문이 끝난 뒤 확인 카드에서 고를 수 있어요.');
        _askNow();
      case ReplyIntent.change:
        await _changeEarlier(reply, text);
      default:
        isAskingAgain
            ? await _answerAgain(now, reply, text)
            : await _answer(now, reply, text);
    }
  }

  Future<void> _answer(ChatQuestion now, ChatReply reply, String text) async {
    final skips =
        reply.intent == ReplyIntent.skip ||
        reply.intent == ReplyIntent.declined;
    if (!skips) _apply(now, reply, text);
    await _refreshPlan();
    final missing = [
      for (final key in now.keys)
        if (answerWord(key, answers).isEmpty) key,
    ];
    final heard = !skips && reply.values.isNotEmpty;
    final hint = missing.isEmpty ? null : retryHint(missing.first);
    // 못 알아들으면 한 번만 다시 묻는다. 출근지를 물었는데 시간만 말했으면 적어 두고 이어서 묻는다.
    if (hint != null && !skips && (_retries == 0 || (heard && _retries < 2))) {
      _retries++;
      _say(heard ? askText(now, answers, plan) : hint);
      return;
    }
    if (missing.isNotEmpty) {
      _markUnknown(missing);
      _say(_missingText(missing.first, reply.intent));
    }
    _note(now, reply);
    await _nextQuestion();
  }

  String _missingText(AnswerKey key, ReplyIntent intent) {
    if (requiredLater(key) case final later?) return later;
    if (intent != ReplyIntent.declined) {
      return '잘 모르는 항목은 미확인으로 두고 넘어갈게요. 질문이 끝나면 직접 고칠 수 있어요.';
    }
    const noRent = '낼 수 있는 월세는 계산하지 않고, 원하는 월세를 직접 여쭤볼게요.';
    final tellsRent =
        key.finance != null &&
        !messages.any((message) => message.text.contains(noRent));
    return '말씀하지 않으셔도 괜찮아요. ${tellsRent ? noRent : '이 항목은 비워 두고 이어 갈게요.'}';
  }

  /// 앞 질문으로 돌아가 다시 물었을 때의 답.
  Future<void> _answerAgain(
    ChatQuestion now,
    ChatReply reply,
    String text,
  ) async {
    if (now != ChatQuestion.priority && reply.values.isEmpty) {
      return _say('어떤 답인지 알아듣지 못했어요. 한 번 더 말씀해 주시거나 ‘그대로 둘게요’를 눌러 주세요.');
    }
    final before = answerWords(now, answers);
    final planBefore = plan;
    _apply(now, reply, text);
    await _refreshPlan();
    _note(now, reply);
    await _continueAfterChange(now, before, planBefore);
  }

  /// '보증금 500으로 바꿀게요'처럼 앞의 답을 말로 바꿀 때.
  Future<void> _changeEarlier(ChatReply reply, String text) async {
    final target = reply.target!;
    if (target.index >= (_returnTo ?? step)) {
      _say('그 내용은 아직 여쭤보지 않았어요. 차례가 되면 여쭤볼게요.');
      return _askNow();
    }
    if (reply.values.isEmpty) return _goBackTo(target.index);
    final before = answerWords(target, answers);
    final planBefore = plan;
    _apply(target, reply, text);
    await _refreshPlan();
    _note(target, reply);
    if (!isAskingAgain) {
      return _continueAfterChange(target, before, planBefore);
    }
    _say(changedText(target, before, answers));
    _askNow();
  }

  /// 앞의 답을 고친 뒤 이어 간다. 낼 수 있는 월세나 부족·충분이 달라졌는데
  /// 월세를 이미 정했으면 월세부터 다시 묻는다.
  Future<void> _continueAfterChange(
    ChatQuestion changed,
    Map<AnswerKey, String> before,
    RentPlan planBefore,
  ) async {
    _say(changedText(changed, before, answers));
    final from = _returnTo ?? step;
    final rentStep = ChatQuestion.rent.index;
    final isEarlier = changed.index < rentStep;
    final moved =
        plan.maxRentWon != planBefore.maxRentWon ||
        plan.level != planBefore.level;
    if (isEarlier && moved && from > rentStep) {
      _moveTo(rentStep, returnTo: from);
      return _say(askText(ChatQuestion.rent, answers, plan));
    }
    final maxRent = plan.maxRentWon;
    if (isEarlier &&
        maxRent != null &&
        maxRent != planBefore.maxRentWon &&
        from != ChatQuestion.deposit.index &&
        from != rentStep) {
      _say(maxRentLine(maxRent));
    }
    if (isAskingAgain) return _nextQuestion();
    rentMenu = null;
    _skipHeard();
    _askNow();
  }

  /// "저렴한 동네 위주로 볼게요": 낼 수 있는 월세로 정하고 주거비를 높인다.
  Future<void> _chooseCheapArea() async {
    final maxRent = plan.maxRentWon!;
    answers
      ..conditions[ConditionKey.rent] = ConditionField(value: maxRent)
      ..saveMode = true
      ..priority = priorityOptions[1];
    _say(
      '최대 월세를 ${formatManwon(maxRent)}으로 적고, 주거비 비중을 높여 볼게요. 비중은 마지막 확인 카드에서 보고 고칠 수 있어요.',
    );
    await _nextQuestion();
  }

  void _apply(ChatQuestion target, ChatReply reply, String text) {
    if (target == ChatQuestion.priority) answers.priority = reply.priority;
    // 사용자가 다시 답한 값이라 전에 확인하거나 지운 값보다 먼저다.
    reply.values.forEach((key, value) => _set(key, value, confirmed: false));
    final kind = switch (target) {
      ChatQuestion.place => LifeSourceKind.destination,
      ChatQuestion.commute => LifeSourceKind.commute,
      ChatQuestion.housing => LifeSourceKind.housing,
      ChatQuestion.facilities => LifeSourceKind.facilities,
      _ => null,
    };
    if (kind != null) _said[kind] = (text, _valueFor(kind));
  }

  void _set(AnswerKey key, Object? value, {required bool confirmed}) {
    if (key.finance case final financeKey?) {
      answers.finance = answers.finance.withValue(financeKey, value as int?);
    } else if (key.condition case final conditionKey?) {
      if (key == AnswerKey.rent && answers.saveMode) {
        answers
          ..saveMode = false
          ..priority = null;
      }
      answers.conditions[conditionKey] = ConditionField(
        value: value,
        confirmed: confirmed && value != null,
        unknown: value == null,
      );
    } else {
      answers.size = value as SizeRange?;
    }
  }

  void _markUnknown(List<AnswerKey> keys) {
    for (final key in keys) {
      if (key.condition case final conditionKey?) {
        answers.conditions[conditionKey] = const ConditionField(unknown: true);
      }
    }
  }

  /// 다르게 받아들인 값은 바로 알려 준다.
  void _note(ChatQuestion target, ChatReply? reply) {
    final housing = answers.housing;
    if (target == ChatQuestion.housing &&
        (reply?.saidRoomByName ?? false) &&
        housing.isNotEmpty) {
      _say(
        '원룸은 집 크기를 뜻해서, 원룸이 많은 오피스텔·빌라·단독·다가구를 함께 골라 두었어요. 나중에 확인 카드에서 바꿀 수 있어요.',
      );
    }
    if (target == ChatQuestion.place &&
        !isAskingAgain &&
        answers.destination != null &&
        (reply?.values.containsKey(AnswerKey.commute) ?? false)) {
      _say(
        '${answers.destination}까지 ${minuteWords(answers.commuteMinutes!)} 안으로 볼게요.',
      );
    }
    if (target == ChatQuestion.facilities &&
        answers.facilities.contains(facilityWithoutData)) {
      _say('쇼핑 시설은 자료가 부족해요. 시설이 없는 것으로 계산하지 않을게요.');
    }
    if (target == ChatQuestion.size || target == ChatQuestion.housing) {
      _noteSize(target);
    }
    if (target == ChatQuestion.rent) {
      final over = (answers.rentWon ?? 0) - (plan.maxRentWon ?? 0);
      if (plan.maxRentWon != null && answers.rentWon != null && over > 0) {
        _say(
          '${formatManwon(answers.rentWon)}은 낼 수 있는 월세보다 ${formatManwon(over)} 많아요. 말씀하신 대로 적어 두고, 확인 카드에서 다시 볼 수 있어요.',
        );
      }
    }
  }

  void _noteSize(ChatQuestion target) {
    if (!answers.hasSize) return;
    final housing = answers.housing;
    final size = sizeText(answers.size!);
    if (housing.length == 1 && housing.single == housingWithoutSize) {
      answers.size = SizeRange.any;
      _say('단독·다가구는 전용면적을 알 수 없어서 집 크기는 조건에 넣지 않을게요.');
    } else if (housing.contains(housingWithoutSize)) {
      _say('집 크기는 전용면적 ${withDirection(size)} 볼게요. 단독·다가구 거래는 면적 기준이 달라서 빠져요.');
    } else if (target == ChatQuestion.size) {
      _say('집 크기는 전용면적 ${withDirection(size)} 볼게요.');
    }
  }

  Future<void> skipQuestion() async {
    final now = question;
    if (now == null || busy) return;
    if (isAskingAgain) return keepAnswer();
    final label = manual ? null : skipLabel(now);
    _markUnknown([
      for (final key in now.keys)
        if (answerWord(key, answers).isEmpty) key,
    ]);
    messages.add(ChatMessage.user(label ?? '이 항목은 나중에 입력할게요.'));
    _say(requiredLater(now.keys.firstOrNull) ?? '괜찮아요. 모르는 값은 미확인으로 두고 계속할게요.');
    await _work(_nextQuestion);
  }

  Future<void> keepAnswer() async {
    if (!isAskingAgain || busy) return;
    messages.add(const ChatMessage.user('그대로 둘게요.'));
    await _work(_nextQuestion);
  }

  void goToPreviousQuestion() {
    if (step < 1 || questionsDone || busy) return;
    messages.add(const ChatMessage.user('이전 질문으로 돌아갈게요.'));
    _goBackTo(step - 1);
    notifyListeners();
  }

  void openManual() {
    if (questionsDone || manual || busy) return;
    manual = true;
    _say('직접 입력해도 괜찮아요. 알고 계신 내용만 적어 주세요.');
    notifyListeners();
  }

  void closeManual() {
    manual = false;
    notifyListeners();
  }

  /// 직접 입력 카드를 냈을 때. 적지 않은 칸은 미확인으로 둔다.
  Future<void> submitManual(
    Map<AnswerKey, Object?> values, {
    String? priority,
  }) async {
    final now = question;
    if (now == null || busy) return;
    final before = answerWords(now, answers);
    final planBefore = plan;
    values.forEach((key, value) => _set(key, value, confirmed: true));
    if (now == ChatQuestion.priority) answers.priority = priority;
    messages.add(const ChatMessage.user('직접 입력한 조건으로 계속할게요.'));
    await _work(() async {
      await _refreshPlan();
      _note(now, null);
      isAskingAgain
          ? await _continueAfterChange(now, before, planBefore)
          : await _nextQuestion();
    });
  }

  void _goBackTo(int target) {
    _moveTo(target, returnTo: _returnTo ?? step);
    _askNow();
  }

  void _moveTo(int target, {int? returnTo}) {
    step = target;
    _returnTo = returnTo;
    manual = false;
    rentMenu = null;
    _retries = 0;
  }

  /// '강남역 한 시간까지요'처럼 통근시간까지 말했으면 다시 묻지 않는다.
  void _skipHeard() {
    if (!isAskingAgain &&
        question == ChatQuestion.commute &&
        answers.commuteMinutes != null) {
      step++;
    }
  }

  Future<void> _nextQuestion() async {
    _moveTo(_returnTo ?? step + 1);
    // 저렴한 동네 위주로 고르면 가장 중요한 것은 주거비로 이미 정해졌다.
    if (answers.saveMode && question == ChatQuestion.priority) step++;
    _skipHeard();
    if (questionsDone) {
      await _openReview();
    } else {
      _askNow();
    }
  }

  void _askNow() {
    final now = question;
    if (now == null) return;
    _say(
      isAskingAgain
          ? askAgainText(now, answers, plan)
          : askText(now, answers, plan),
    );
  }

  Future<void> _openReview() async {
    await _refreshSuggestion();
    answers.weights = suggestion.weights;
    // 이번 대화에서 다른 것을 가장 중요하다고 했으면 이번 답이 먼저다.
    final last = lastWeights;
    if (isMember && last != null) {
      final lastLabel = (await _repositories.chat.suggestWeights(last.priority))
          .label;
      if (answers.priority == null || suggestion.label == lastLabel) {
        last.applyTo(answers);
      }
    }
    _say(
      '이야기해 주신 내용을 아래 카드에 모았어요. ${answers.saveMode ? '월세를 아낄 수 있게 주거비 비중을 높여 제안했어요. ' : ''}잘못 알아들은 값은 고치고, 예산과 비중도 함께 확인해 주세요.',
    );
    await _refreshLife();
  }

  void _say(String text, {MessageAction? action}) =>
      messages.add(ChatMessage.bot(text, action: action));

  // ------------------------------------------------------------ 확인 카드 --

  /// 확인 카드에서 조건 한 칸을 고쳤을 때. null이면 비운 것이다.
  void setCondition(ConditionKey key, Object? value) {
    answers.conditions[key] = value == null
        ? const ConditionField(deleted: true)
        : ConditionField(value: value, confirmed: true);
    _changed();
    _refreshAll();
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

  Future<void> setPriority(String? priority) async {
    answers.priority = priority;
    _changed();
    await _refreshSuggestion();
    answers.weights = suggestion.weights;
    _weightBase = null;
    await _refreshLife();
    _changed();
  }

  /// 같은 항목을 끝까지 올렸다 내려도 나머지 둘의 비율을 잃지 않게,
  /// 움직이기 전 값에서 계산한다.
  void setWeight(ScoreKind kind, int value) {
    final base = _weightBase;
    final from = base != null && base.$1 == kind ? base.$2 : answers.weights;
    _weightBase = (kind, from);
    answers.weights = from.balanced(kind, value);
    _changed();
  }

  void setLifeLevel(String group, LifeLevel level) {
    answers.lifeLevels[group] = level;
    _changed();
  }

  void resetLifeLevels() {
    answers.lifeLevels.clear();
    _changed();
  }

  bool get usesLastWeights =>
      isMember && !isEditing && (lastWeights?.isUsedBy(answers) ?? false);

  Future<void> applyLastWeights() async {
    lastWeights?.applyTo(answers);
    _weightBase = null;
    _changed();
    await _refreshSuggestion();
    await _refreshLife();
    _notify();
  }

  Future<void> dropLastWeights() async {
    answers.lifeLevels.clear();
    await setPriority(answers.priority);
  }

  ReviewProblem? get reviewProblem {
    final size = answers.size ?? SizeRange.any;
    if (answers.destination == null) return ReviewProblem.place;
    if (answers.commuteMinutes == null) return ReviewProblem.commute;
    if (answers.finance[FinanceKey.income] == null) return ReviewProblem.income;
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
    if (answers.weights.infrastructure > 0 &&
        answers.groupsAt(LifeLevel.off).length == facilityGroups.length) {
      return ReviewProblem.lifeAllOff;
    }
    return null;
  }

  /// 결과를 본 뒤 같은 카드로 돌아온다.
  void startEditing() {
    if (phase != RecommendPhase.ready || isEditing) return;
    _beforeEdit = answers.copy();
    notifyListeners();
  }

  /// "바꾸지 않고 결과 보기".
  void cancelEditing() {
    if (!isEditing) return;
    answers = _beforeEdit!;
    _beforeEdit = null;
    _weightBase = null;
    notifyListeners();
    _refreshAll();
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
      if (before.weights != answers.weights ||
          !same(before.lifeLevels, answers.lifeLevels))
        '비중',
      if (before.lifeType != answers.lifeType) '생활유형',
    ];
  }

  Future<void> _refreshAll() async {
    await _refreshPlan();
    await _refreshSuggestion();
    await _refreshLife();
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
      // 계산하지 못해도 대화와 추천은 계속할 수 있다. 옛 계산을 새 값처럼 보이지 않게 비운다.
      if (generation != _planGeneration) return;
      plan = RentPlan.unknown;
      financeSummary = null;
    }
  }

  Future<void> _refreshSuggestion() async {
    try {
      suggestion = await _repositories.chat.suggestWeights(answers.priority);
    } on DataException {
      suggestion = const WeightSuggestion(Weights.standard);
    }
  }

  // ------------------------------------------------------------ 생활유형 --

  String _valueFor(LifeSourceKind kind) => switch (kind) {
    LifeSourceKind.destination => answerWord(AnswerKey.destination, answers),
    LifeSourceKind.commute => answerWord(AnswerKey.commute, answers),
    LifeSourceKind.housing => answerWord(AnswerKey.housing, answers),
    LifeSourceKind.facilities => answerWord(AnswerKey.facilities, answers),
    LifeSourceKind.priority || LifeSourceKind.note => '',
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
    if (answers.priority case final priority?)
      LifeSource(LifeSourceKind.priority, priority),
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
      // 정해 둔 유형은 마음대로 지우지 않고, 맞는지 다시 물어본다.
      if (_lifeSourceKey != null) lifeSourcesChanged = true;
      _lifeSourceKey = key;
      lifeReading = reading;
    } on DataException {
      // 유형을 읽지 못해도 추천은 계속할 수 있다.
    }
  }

  /// 지금 보여 줄 유형. 확인한 유형이 먼저다.
  LifeType? get shownLifeType => answers.lifeType ?? lifeReading.suggested;

  Future<void> setLifeNote(String text) async {
    lifeNote = text;
    await _refreshLife();
    _notify();
  }

  void postponeLifeType() {
    lifePostponed = true;
    notifyListeners();
  }

  /// 유형을 정하거나 뺀다. 결과를 보는 중이면 몰래 바꾸지 않고 확인 카드로 돌아간다.
  LifeTypeEffect setLifeType(LifeType? type, {bool byHand = false}) {
    lifeSourcesChanged = false;
    lifePostponed = false;
    lifePickedByHand = byHand;
    final next = answers.copy()..lifeType = type;
    for (final group in type?.groups ?? const <String>[]) {
      if (next.lifeLevels[group] != LifeLevel.high) {
        next.lifeLevels.remove(group);
      }
    }
    final changes = !mapEquals(answers.allLifeLevels, next.allLifeLevels);
    final showsResult = phase == RecommendPhase.ready && !isEditing;
    if (changes && showsResult) _beforeEdit = answers.copy();
    answers = next;
    _changed();
    return !changes
        ? LifeTypeEffect.same
        : showsResult
        ? LifeTypeEffect.editing
        : LifeTypeEffect.review;
  }

  // ---------------------------------------------------------------- 추천 --

  /// 확인 카드의 버튼. 확정한 조건을 이때 한 번에 보낸다(결정 18번).
  Future<void> submitReview() async {
    if (phase == RecommendPhase.loading || reviewProblem != null) return;
    for (final key in ConditionKey.values) {
      final value = answers.field(key).value;
      if (value != null) {
        answers.conditions[key] = ConditionField(value: value, confirmed: true);
      }
    }
    lifeTypeChanged = isEditing && _beforeEdit!.lifeType != answers.lifeType;
    // 다시 추천받을 때만 지난 순위와 견준다.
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
    notifyListeners();
  }

  Future<void> _recommend({String? reason}) async {
    if (phase == RecommendPhase.loading) return;
    final generation = ++_generation;
    phase = RecommendPhase.loading;
    stage = RecommendStage.loadRegions;
    loadingReason = reason;
    failureMessage = null;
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
  /// 통근이 짧은 순서이고, 지금 보는 범위 안의 순위를 함께 준다.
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
      // 지난 기록을 읽지 못해도 새 추천은 받을 수 있다.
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
    _disposed = true;
    super.dispose();
  }
}
