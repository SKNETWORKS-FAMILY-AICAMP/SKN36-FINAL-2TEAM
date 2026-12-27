import '../models/member.dart';
import '../repositories.dart';

/// 카카오에 연결하지 않는 로그인 체험. 앱을 다시 켜면 로그아웃된다.
class FakeAuthRepository implements AuthRepository {
  Member? _member;

  /// 전에 써 본 회원으로 로그인했는지. 예시 기록을 넣을지 정한다.
  bool hasUsedBefore = false;

  @override
  Member? get member => _member;

  @override
  Future<KakaoVisit> visitKakao({required bool asNewcomer}) async {
    if (asNewcomer) return KakaoVisit.newcomer;
    hasUsedBefore = true;
    _member = const Member(nickname: '체험 계정');
    return KakaoVisit.member;
  }

  @override
  Future<void> completeSignUp() async =>
      _member = const Member(nickname: '체험 계정');

  @override
  Future<void> signOut() async => _member = null;

  @override
  Future<void> leave() async {
    _member = null;
    hasUsedBefore = false;
  }
}
