import '../models/policy.dart';
import '../models/visit.dart';
import '../repositories.dart';
import 'fake_auth_repository.dart';

/// 내 정보를 메모리에만 둔다. 앱을 다시 켜면 비워진다.
class FakeProfileRepository implements ProfileRepository {
  FakeProfileRepository({this._now = DateTime.now});
  final DateTime Function() _now;

  Map<String, String> _basic = const {};
  SavedPolicyInfo? _policyInfo;
  final Set<String> _saved = {};

  @override
  Future<Map<String, String>> basicInfo() async => _basic;

  @override
  Future<void> saveBasicInfo(Map<String, String> info) async =>
      _basic = Map.unmodifiable(info);

  @override
  Future<SavedPolicyInfo?> policyInfo() async => _policyInfo;

  @override
  Future<SavedPolicyInfo> savePolicyInfo(PolicyAnswers answers) async =>
      _policyInfo = SavedPolicyInfo(Map.unmodifiable(answers), _now());

  @override
  Future<void> deletePolicyInfo() async => _policyInfo = null;

  @override
  Future<Set<String>> savedPolicies() async => {..._saved};

  @override
  Future<void> setPolicySaved(String id, {required bool saved}) async =>
      saved ? _saved.add(id) : _saved.remove(id);
}

/// 점검표를 메모리에만 둔다. 전에 써 본 회원이면 예시 한 장을 넣는다.
class FakeVisitRepository implements VisitRepository {
  FakeVisitRepository(this._auth, {this._now = DateTime.now});
  final FakeAuthRepository _auth;
  final DateTime Function() _now;
  final List<VisitSheet> _sheets = [];
  bool _seeded = false;

  @override
  Future<List<VisitSheet>> sheets() async {
    if (!_seeded && _auth.hasUsedBefore) {
      _seeded = true;
      _sheets.add(_example());
    }
    return List.unmodifiable(_sheets);
  }

  @override
  Future<void> save(VisitSheet sheet) async {
    final index = _sheets.indexWhere((old) => old.id == sheet.id);
    index < 0 ? _sheets.insert(0, sheet) : _sheets[index] = sheet;
  }

  @override
  Future<void> delete(String id) async =>
      _sheets.removeWhere((sheet) => sheet.id == id);

  VisitSheet _example() => VisitSheet(
    id: 'visit-example',
    district: '영등포구',
    dong: '신길7동',
    name: '역 근처 원룸 (예시)',
    date: _now().subtract(const Duration(days: 5)),
    stage: VisitStage.after,
    isDone: true,
    notes: '낮에 다시 가서 창문 방향과 소음 확인하기',
    marks: {
      for (final item in VisitSheet.items) item: VisitMark.checked,
      (stage: VisitStage.during, index: 2): VisitMark.again,
      (stage: VisitStage.during, index: 3): VisitMark.unknown,
      (stage: VisitStage.after, index: 1): VisitMark.unknown,
    },
  );
}
