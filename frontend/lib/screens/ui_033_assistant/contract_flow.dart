import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../data/models/contract.dart';
import '../../data/models/legal.dart';
import '../../data/repositories.dart';

enum ContractStep {
  start('동네·동의'),
  upload('가리고 올리기'),
  mask('가림 확인'),
  fields('금액·날짜 확인'),
  clauses('특약·표준계약서 비교'),
  schedule('일정 등록'),
  done('등록 확인');

  const ContractStep(this.label);
  final String label;
}

/// 계약서 확인하기. 사용자가 확인한 뒤에만 다음 단계로 넘어간다(결정 25번).
class ContractFlow extends ChangeNotifier {
  ContractFlow(this._repository, this._say);
  final ContractRepository _repository;
  final ValueChanged<String> _say;

  ContractStep step = ContractStep.start;
  bool isBusy = false;
  String? error;

  /// 계약서와 이어 둘 동의 번호. 빈 글자면 추천과 관계없는 계약서다.
  String? regionCode;
  bool hasConsent = false;

  /// 여섯 가지를 모두 가렸다고 표시했는지.
  bool saysMasked = false;
  MaskCheck? mask;

  /// 지난번에 덜 가린 자리. 다시 올릴 때 보여 준다.
  List<MaskSpot> maskAgain = const [];

  /// 개인정보가 아니라고 고른 자리.
  final Set<int> cleared = {};
  bool isExpired = false;

  /// 파일을 읽어 채웠는지. 직접 적으면 특약을 살펴보지 못한다.
  ContractRead? read;
  List<ContractClause> clauses = const [];
  int clauseIndex = 0;

  int? depositWon;
  int? rentWon;
  DateTime? start;
  DateTime? end;
  final Set<String> _confirmed = {};

  /// 등록한 일정의 이름과 날짜.
  List<(String, DateTime)> events = const [];

  SampleContract? _sample;
  Timer? _expiry;

  /// 지우거나 새로 올린 뒤에 늦게 온 답을 버리는 데 쓴다.
  int _run = 0;

  @override
  void dispose() {
    _run++;
    _expiry?.cancel();
    super.dispose();
  }

  void _notify() => notifyListeners();

  void setRegion(String admCode) {
    regionCode = admCode;
    _notify();
  }

  void setConsent(bool value) {
    hasConsent = value;
    _notify();
  }

  void setSaysMasked(bool value) {
    saysMasked = value;
    _notify();
  }

  void goToUpload() {
    if (!hasConsent) return;
    step = ContractStep.upload;
    _notify();
  }

  void goToStart() {
    step = ContractStep.start;
    _notify();
  }

  Future<void> upload(SampleContract sample) async {
    if (!saysMasked || isBusy) return;
    _sample = sample;
    maskAgain = const [];
    mask = null;
    cleared.clear();
    isExpired = false;
    step = ContractStep.mask;
    await _wait(() async {
      final checked = await _repository.checkMask(sample);
      return () {
        mask = checked;
        _watchExpiry();
        _say(switch (checked.result) {
          MaskResult.unreadable => '계약서를 읽지 못했어요. 다시 올리거나 금액과 날짜만 직접 적을 수 있어요.',
          MaskResult.numbersLeft =>
            '번호가 남아 있어서 분석하지 않고 파일을 바로 지웠어요. 가릴 자리를 확인해 주세요.',
          MaskResult.needsAnswer => '이름이나 주소처럼 보이는 글자가 있어요. 개인정보인지 확인해 주세요.',
          MaskResult.passed => '덜 가린 곳이 보이지 않아요. 한 번 더 보고 분석을 시작해 주세요.',
        });
      };
    });
  }

  /// 덜 가린 파일은 1시간 안에 고르지 않으면 지워진다.
  void _watchExpiry() {
    _expiry?.cancel();
    final until = mask?.answerBy;
    if (until == null) return;
    _expiry = Timer(until.difference(DateTime.now()), () {
      if (step != ContractStep.mask) return;
      isExpired = true;
      _notify();
    });
  }

  void setCleared(int index, bool isFine) {
    isFine ? cleared.add(index) : cleared.remove(index);
    _notify();
  }

  void maskOnceMore() {
    final found = mask?.found ?? const <MaskSpot>[];
    maskAgain = isExpired
        ? const []
        : [
            for (final (index, spot) in found.indexed)
              if (!cleared.contains(index)) spot,
          ];
    _expiry?.cancel();
    mask = null;
    saysMasked = false;
    step = hasConsent ? ContractStep.upload : ContractStep.start;
    _notify();
  }

  bool get canAnalyze => switch (mask?.result) {
    MaskResult.passed => true,
    MaskResult.needsAnswer =>
      !isExpired && cleared.length == mask!.found.length,
    _ => false,
  };

  Future<void> analyze() async {
    if (!canAnalyze || isBusy) return;
    _expiry?.cancel();
    final sample = _sample!;
    await _wait(() async {
      final (contract, found) = await (
        _repository.read(sample),
        _repository.clauses(sample),
      ).wait;
      return () {
        read = contract;
        clauses = found;
        depositWon = contract.deposit.won;
        rentWon = contract.rent.won;
        start = contract.start;
        end = contract.end;
        _confirmed.clear();
        step = ContractStep.fields;
        _say('계약서에서 금액과 날짜를 읽었어요. 맞는지 확인해 주세요.');
      };
    });
  }

  /// 파일 없이 금액과 날짜만 적는다.
  void writeByHand() {
    _expiry?.cancel();
    read = null;
    clauses = const [];
    depositWon = rentWon = start = end = null;
    step = ContractStep.fields;
    _notify();
  }

  void setDeposit(int? won) {
    depositWon = won;
    _notify();
  }

  void setRent(int? won) {
    rentWon = won;
    _notify();
  }

  void setStart(DateTime date) {
    start = date;
    _notify();
  }

  void setEnd(DateTime date) {
    end = date;
    _notify();
  }

  /// 숫자와 닮은 글자를 바꿔 읽은 금액이면 사용자가 맞다고 해야 넘어간다.
  bool needsConfirm(ReadMoney? money, int? won) =>
      money != null &&
      money.changed.isNotEmpty &&
      !money.isConfirmedTwice &&
      money.won == won &&
      !_confirmed.contains(money.raw);

  void confirmMoney(ReadMoney money) {
    _confirmed.add(money.raw);
    _notify();
  }

  /// 다음으로 넘어가지 못하는 이유.
  String? get fieldProblem {
    if (depositWon == null) return '보증금을 확인하고 적어 주세요.';
    if (rentWon == null) return '월세를 확인하고 적어 주세요.';
    if (needsConfirm(read?.deposit, depositWon)) {
      return '보증금이 계약서와 같은지 확인해 주세요.';
    }
    if (needsConfirm(read?.rent, rentWon)) return '월세가 계약서와 같은지 확인해 주세요.';
    if (start == null) return '계약 시작일을 골라 주세요.';
    if (end == null) return '계약 종료일을 골라 주세요.';
    if (!end!.isAfter(start!)) return '계약 종료일은 시작일보다 뒤여야 해요.';
    return null;
  }

  void confirmFields() {
    if (fieldProblem != null) return;
    if (read == null) {
      step = ContractStep.schedule;
      _say('적어 주신 날짜로 일정을 등록할 수 있어요.');
    } else {
      step = ContractStep.clauses;
      _say('금액과 날짜를 확인했어요. 특약을 표준계약서와 비교했어요. 실제 계약서 내용은 다시 확인해 주세요.');
    }
    _notify();
  }

  void showGround(int index) {
    clauseIndex = index;
    _notify();
  }

  void goToSchedule() {
    step = ContractStep.schedule;
    _notify();
  }

  /// 재계약 준비를 시작할 날. 끝나기 90일 전이고, 계약이 짧으면 시작일이다.
  DateTime get suggestedReminder {
    final ready = DateTime(end!.year, end!.month, end!.day - 90);
    return ready.isAfter(start!) ? ready : start!;
  }

  void register({required DateTime moveIn, required DateTime remind}) {
    events = [
      ('입주 예정일', moveIn),
      ('재계약·이사 준비를 시작할 날', remind),
      ('계약이 끝나는 날', end!),
    ];
    step = ContractStep.done;
    _say('예시 계약 일정을 이 화면에 등록했어요. 실제 알림은 보내지 않아요.');
    _notify();
  }

  /// 확인을 마친 계약. 알림 설정과 신청서 도움말이 가져다 쓴다.
  ContractTerms? get confirmed => step != ContractStep.done
      ? null
      : ContractTerms(
          depositWon: depositWon!,
          rentWon: rentWon!,
          start: start!,
          end: end!,
        );

  Future<void> clear() async {
    _run++;
    _expiry?.cancel();
    step = ContractStep.start;
    isBusy = false;
    error = regionCode = mask = read = _sample = null;
    hasConsent = saysMasked = isExpired = false;
    maskAgain = const [];
    clauses = const [];
    events = const [];
    clauseIndex = 0;
    cleared.clear();
    _confirmed.clear();
    depositWon = rentWon = start = end = null;
    _notify();
    await _repository.delete();
  }

  /// [work]가 끝나면 받은 함수로 상태를 바꾼다. 그사이 지웠으면 버린다.
  Future<void> _wait(Future<VoidCallback> Function() work) async {
    final run = ++_run;
    isBusy = true;
    error = null;
    _notify();
    VoidCallback? apply;
    String? problem;
    try {
      apply = await work();
    } on DataException catch (exception) {
      problem = exception.message;
    }
    if (run != _run) return;
    isBusy = false;
    error = problem;
    apply?.call();
    _notify();
  }
}
