import 'package:flutter/foundation.dart';

import '../../data/models/notice.dart';
import '../../data/repositories.dart';

enum PushState { off, on, blocked }

/// 알림 화면에서 바로 보여 줄 자리.
enum NoticeSpot { list, detail, settings }

/// 회원의 알림함과 일정. 머리말의 종과 마이페이지가 함께 쓴다.
class NoticeController extends ChangeNotifier {
  NoticeController(this._repository);
  final NoticeRepository _repository;

  NoticeSettings settings = const NoticeSettings();
  List<Notice> notices = const [];
  List<PolicyDeadline> deadlines = const [];
  Set<String> movingChecks = const {};
  String? selectedId;
  String? error;

  /// 앱 알림 체험 상태. 실제 권한을 묻거나 알림을 보내지 않는다.
  PushState push = PushState.off;

  /// 다른 곳에서 눌러 왔을 때 한 번만 쓰는 자리. 화면이 옮겨 간 뒤 비운다.
  NoticeSpot? spot;
  int _run = 0;

  @override
  void dispose() {
    _run++;
    super.dispose();
  }

  int get unread => notices.where((notice) => notice.isNew).length;
  Notice? get selected =>
      notices.where((notice) => notice.id == selectedId).firstOrNull;

  Future<void> load() async {
    final run = ++_run;
    error = null;
    try {
      final loaded = await _repository.settings();
      final (list, policies, checks) = await (
        _repository.notices(),
        _repository.policyDeadlines(),
        loaded.movingDate == null
            ? Future.value(<String>{})
            : _repository.movingChecks(loaded.movingDate!),
      ).wait;
      if (run != _run) return;
      settings = loaded;
      notices = list;
      deadlines = policies;
      movingChecks = checks;
    } on DataException catch (exception) {
      if (run != _run) return;
      error = exception.message;
    } on ParallelWaitError {
      if (run != _run) return;
      error = '알림을 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.';
    }
    notifyListeners();
  }

  void goTo(NoticeSpot value) {
    spot = value;
    notifyListeners();
  }

  /// 아직 확인하지 않은 납입일 중 가장 가까운 날. 월말에는 다음 달 것을 미리
  /// 확인할 수 있어서, 이번 달과 다음 달을 모두 본다.
  DateTime? nextRentDay(DateTime today) {
    final day = settings.rentDay;
    if (day == null) return null;
    final confirmed = {
      for (final notice in notices)
        if (notice.kind == NoticeKind.rent && notice.isDone) notice.due,
    };
    final startOfToday = DateTime(today.year, today.month, today.day);
    for (final offset in [0, 1]) {
      final due = monthlyDue(today, offset, day);
      if (!due.isBefore(startOfToday) && !confirmed.contains(due)) return due;
    }
    return monthlyDue(today, 2, day);
  }

  /// 열면 읽은 것으로 표시한다.
  Future<void> open(Notice notice) async {
    selectedId = notice.id;
    goTo(NoticeSpot.detail);
    if (!notice.isNew) return;
    await _repository.markRead([notice.id]);
    await load();
  }

  Future<void> markAllRead(Iterable<Notice> shown) async {
    await _repository.markRead([for (final notice in shown) notice.id]);
    await load();
  }

  Future<void> setDone(Notice notice, {required bool done}) async {
    await _repository.setDone(notice.id, done: done);
    await load();
  }

  Future<void> saveSettings(NoticeSettings value) async {
    await _repository.saveSettings(value.copyWith(isExample: false));
    await load();
  }

  Future<void> turnOff(NoticeKind kind) => saveSettings(
    settings.copyWith(enabled: {...settings.enabled}..remove(kind)),
  );

  Future<void> checkMoving(String task, {required bool checked}) async {
    final date = settings.movingDate;
    if (date == null) return;
    await _repository.setMovingCheck(date, task, checked: checked);
    await load();
  }

  void setPush(PushState value) {
    push = value;
    notifyListeners();
  }

  void clear() {
    _run++;
    settings = const NoticeSettings();
    notices = const [];
    deadlines = const [];
    movingChecks = const {};
    selectedId = error = null;
    spot = null;
    push = PushState.off;
    notifyListeners();
  }
}
