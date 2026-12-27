import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../data/models/visit.dart';
import '../../data/repositories.dart';

/// 집 점검표. 집마다 한 장이고, 회원이면 표시할 때마다 저장한다.
class VisitFlow extends ChangeNotifier {
  VisitFlow(this._repository, {required this.isMember});
  final VisitRepository _repository;
  final bool Function() isMember;

  List<VisitSheet> sheets = const [];
  VisitSheet? current;
  bool _isMaking = false;
  Timer? _saving;

  @override
  void dispose() {
    _saving?.cancel();
    super.dispose();
  }

  /// 새 점검표를 만드는 화면인지. 쓴 것이 없으면 바로 만든다.
  bool get isMaking => current == null && (_isMaking || sheets.isEmpty);

  void openList() {
    current = null;
    _isMaking = false;
    notifyListeners();
  }

  void startNew() {
    _isMaking = true;
    notifyListeners();
  }

  Future<void> create({
    String? district,
    String? dong,
    String name = '',
    DateTime? date,
  }) {
    _isMaking = false;
    return _put(
      VisitSheet(
        id: 'visit-${DateTime.now().microsecondsSinceEpoch}',
        district: district,
        dong: dong,
        name: name,
        date: date,
      ),
    );
  }

  void open(VisitSheet sheet) {
    current = sheet;
    notifyListeners();
  }

  /// 한 줄에는 하나만 표시한다. 같은 것을 다시 누르면 풀린다.
  Future<void> mark(VisitItem item, VisitMark mark) {
    final marks = {...current!.marks};
    marks[item] == mark ? marks.remove(item) : marks[item] = mark;
    return _put(current!.copyWith(marks: marks));
  }

  /// 표시한 줄과 그다음 한 줄만 누를 수 있다.
  bool canMark(VisitItem item) =>
      current!.marks.containsKey(item) || nextItem == item;

  VisitItem? get nextItem => VisitSheet.items
      .where((item) => item.stage == current!.stage)
      .where((item) => !current!.marks.containsKey(item))
      .firstOrNull;

  /// 메모는 적는 동안 화면을 다시 그리지 않고, 잠시 멈추면 저장한다.
  void write(String notes) {
    final sheet = current!.copyWith(notes: notes);
    _replace(sheet);
    if (!isMember()) return;
    _saving?.cancel();
    _saving = Timer(
      const Duration(milliseconds: 600),
      () => _repository.save(sheet),
    );
  }

  Future<void> goTo(VisitStage stage) =>
      _put(current!.copyWith(stage: stage, isDone: false));

  Future<void> next() {
    final stage = current!.stage.next;
    return _put(
      stage == null
          ? current!.copyWith(isDone: true)
          : current!.copyWith(stage: stage),
    );
  }

  /// 마친 점검표를 다시 볼 것이 있는 단계부터 이어서 고친다.
  Future<void> edit() =>
      goTo(current!.left.firstOrNull?.stage ?? VisitStage.before);

  Future<void> delete(VisitSheet sheet) async {
    sheets = [
      for (final old in sheets)
        if (old.id != sheet.id) old,
    ];
    if (current?.id == sheet.id) current = null;
    notifyListeners();
    if (isMember()) await _repository.delete(sheet.id);
  }

  Future<void> _put(VisitSheet sheet) async {
    _saving?.cancel();
    _replace(sheet);
    notifyListeners();
    if (isMember()) await _repository.save(sheet);
  }

  void _replace(VisitSheet sheet) {
    final isNew = !sheets.any((old) => old.id == sheet.id);
    sheets = [
      if (isNew) sheet,
      for (final old in sheets) old.id == sheet.id ? sheet : old,
    ];
    current = sheet;
  }

  /// 로그인하면 쓰던 점검표를 계정에 남기고 전에 쓴 것과 함께 보여 준다.
  Future<void> onSignedIn() async {
    for (final sheet in sheets.reversed) {
      await _repository.save(sheet);
    }
    sheets = await _repository.sheets();
    notifyListeners();
  }

  void clear() {
    _saving?.cancel();
    sheets = const [];
    current = null;
    _isMaking = false;
    notifyListeners();
  }
}
