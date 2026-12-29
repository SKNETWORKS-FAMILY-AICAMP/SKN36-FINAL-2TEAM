import 'package:flutter/foundation.dart';

import '../../data/models/policy.dart';
import '../../data/repositories.dart';

enum SaveStep {
  /// 이번만 쓴다. 처음에는 늘 이 상태다(결정 15번).
  once,
  consent,
  saved,
}

/// 정책 찾기와 신청 서류 준비. 두 일이 고른 정책과 답을 함께 쓴다.
class PolicyFlow extends ChangeNotifier {
  PolicyFlow(this._repositories);
  final AppRepositories _repositories;

  PolicyList? list;
  String? error;
  PolicyArea? area;
  Policy? selected;
  PolicyCheck? check;

  /// 결과 보기를 누른 정책.
  final Set<String> _checked = {};

  /// 답은 대화에 남기지 않는다. 저장하기를 고르면 공통 질문의 답만 저장한다.
  final PolicyAnswers answers = {};
  SaveStep saveStep = SaveStep.once;

  /// 저장해 둔 답. 내 정보 화면에서 고치거나 지운다.
  SavedPolicyInfo? info;
  Set<String> saved = {};
  final Map<String, Set<int>> _readyPapers = {};
  int _run = 0;
  Future<void>? _signingIn;

  @override
  void dispose() {
    _run++;
    super.dispose();
  }

  String? get ageBand => answers['age'];
  bool get showsResult => _checked.contains(selected?.id);

  List<Policy> get visible => [
    for (final policy in list?.possible ?? const <Policy>[])
      if (area == null || policy.area == area) policy,
  ];

  List<Policy> get savedPolicies => [
    for (final policy in [...?list?.possible, ...?list?.excluded])
      if (saved.contains(policy.id)) policy,
  ];

  /// 저장한 지 1년이 지나 그대로인지 다시 물어야 하는지.
  bool get isInfoOld => info?.isOldOn(DateTime.now()) ?? false;

  Set<int> get readyPapers => _readyPapers[selected?.id] ?? const {};

  Future<void> load() => _refresh();

  /// 나이에 맞춰 목록을, 고른 정책이 있으면 질문과 결과를 다시 받는다.
  Future<void> _refresh() async {
    final run = ++_run;
    error = null;
    notifyListeners();
    try {
      final policies = _repositories.policies;
      final (newList, newCheck) = await (
        policies.list(ageBand: ageBand),
        selected == null
            ? Future<PolicyCheck?>.value()
            : policies.check(selected!.id, answers),
      ).wait;
      if (run != _run) return;
      list = newList;
      check = newCheck;
    } on ParallelWaitError {
      if (run != _run) return;
      error = '정책을 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.';
    }
    notifyListeners();
  }

  void setArea(PolicyArea? value) {
    area = value;
    notifyListeners();
  }

  /// null이면 모르겠다고 한 것이다.
  Future<void> answer(String id, String? value) {
    value == null ? answers.remove(id) : answers[id] = value;
    return _refresh();
  }

  Future<void> select(String? id) async {
    if (list == null) await _refresh();
    selected = list?.find(id);
    check = null;
    await _refresh();
  }

  void showResult() {
    _checked.add(selected!.id);
    notifyListeners();
  }

  void setPaperReady(int index, bool isReady) {
    final ready = _readyPapers.putIfAbsent(selected!.id, () => {});
    isReady ? ready.add(index) : ready.remove(index);
    notifyListeners();
  }

  // -------------------------------------------------------------- 회원 --

  /// 로그인하자마자 저장해도 불러온 목록이 덮어쓰지 않게 [_signingIn]을 기다린다.
  Future<void> setSaved(String id, bool isSaved) async {
    await _signingIn;
    isSaved ? saved.add(id) : saved.remove(id);
    notifyListeners();
    await _repositories.profile.setPolicySaved(id, saved: isSaved);
  }

  void askToSave() {
    saveStep = SaveStep.consent;
    notifyListeners();
  }

  void useOnce() {
    saveStep = SaveStep.once;
    notifyListeners();
  }

  /// 여러 정책이 함께 묻는 답만 남긴다. 정책마다 다른 답은 저장하지 않는다.
  Future<void> saveAnswers() =>
      saveInfo({for (final key in profileQuestions.keys) key: ?answers[key]});

  Future<void> saveInfo(PolicyAnswers values) async {
    info = await _repositories.profile.savePolicyInfo(values);
    saveStep = SaveStep.saved;
    for (final key in profileQuestions.keys) {
      final value = values[key];
      value == null ? answers.remove(key) : answers[key] = value;
    }
    await _refresh();
  }

  /// 저장한 답이 지금도 맞다고 한 것이다. 확인한 날짜만 오늘로 바뀐다.
  Future<void> confirmInfo() => saveInfo(info!.answers);

  Future<void> deleteInfo() async {
    info = null;
    saveStep = SaveStep.once;
    notifyListeners();
    await _repositories.profile.deletePolicyInfo();
  }

  Future<void> onSignedIn() => _signingIn = _loadMember();

  Future<void> _loadMember() async {
    final (ids, stored) = await (
      _repositories.profile.savedPolicies(),
      _repositories.profile.policyInfo(),
    ).wait;
    saved = {...ids};
    info = stored;
    if (stored != null) {
      saveStep = SaveStep.saved;
      // 방금 답한 것이 저장해 둔 것보다 먼저다.
      stored.answers.forEach(
        (key, value) => answers.putIfAbsent(key, () => value),
      );
    }
    await _refresh();
  }

  void clear() {
    _run++;
    list = null;
    error = area = selected = check = info = null;
    saved = {};
    saveStep = SaveStep.once;
    answers.clear();
    _checked.clear();
    _readyPapers.clear();
    notifyListeners();
  }
}
