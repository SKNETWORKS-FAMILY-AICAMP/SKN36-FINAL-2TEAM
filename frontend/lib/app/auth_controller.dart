import 'package:flutter/foundation.dart';

import '../data/models/member.dart';
import '../data/repositories.dart';

/// 로그인 상태. 머리말과 마이페이지처럼 회원 여부에 따라 달라지는 화면이 듣는다.
class AuthController extends ChangeNotifier {
  AuthController(this._repository);
  final AuthRepository _repository;

  Member? get member => _repository.member;
  bool get isMember => member != null;

  Future<KakaoVisit> visitKakao({required bool asNewcomer}) async {
    final visit = await _repository.visitKakao(asNewcomer: asNewcomer);
    notifyListeners();
    return visit;
  }

  Future<void> completeSignUp() async {
    await _repository.completeSignUp();
    notifyListeners();
  }

  Future<void> leave() async {
    await _repository.leave();
    notifyListeners();
  }

  Future<void> signOut() async {
    await _repository.signOut();
    notifyListeners();
  }
}
