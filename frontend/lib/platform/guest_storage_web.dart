import 'dart:js_interop';

import 'guest_storage.dart';

GuestStorage createGuestStorage() => _SessionStorage();

/// 탭 안에만 남는 저장소. 공용 PC에서 다음 사람이 보지 못하도록
/// localStorage와 쿠키는 쓰지 않는다(결정 24번).
class _SessionStorage implements GuestStorage {
  static const _key = 'guest_session';

  @override
  late final bool isAvailable = _canWrite();

  /// 브라우저 설정에 따라 저장소를 여는 것만으로도 오류가 난다.
  bool _canWrite() {
    try {
      _sessionStorage
        ..setItem('$_key.check', '1')
        ..removeItem('$_key.check');
      return true;
    } on Object {
      return false;
    }
  }

  @override
  Future<String?> read() async => _sessionStorage.getItem(_key);

  @override
  Future<void> write(String text) async => _sessionStorage.setItem(_key, text);

  @override
  Future<void> delete() async => _sessionStorage.removeItem(_key);
}

@JS('sessionStorage')
external _Storage get _sessionStorage;

extension type _Storage(JSObject _) implements JSObject {
  external String? getItem(String key);
  external void setItem(String key, String value);
  external void removeItem(String key);
}
