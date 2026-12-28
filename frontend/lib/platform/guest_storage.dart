export 'guest_storage_app.dart'
    if (dart.library.js_interop) 'guest_storage_web.dart';

/// 비회원 값을 글자로 넣어 두는 곳. 무엇을 언제 지울지는 `GuestSession`이 정한다.
abstract interface class GuestStorage {
  /// false이면 보관 없이 추천까지 진행한다.
  bool get isAvailable;

  Future<String?> read();
  Future<void> write(String text);
  Future<void> delete();
}
