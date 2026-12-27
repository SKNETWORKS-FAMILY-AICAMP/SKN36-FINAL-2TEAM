import 'guest_storage.dart';

GuestStorage createGuestStorage() => const _NotReadyStorage();

/// 앱은 암호화해서 보관해야 하는데(결정 24번) 아직 암호화 저장 패키지를 넣지 않았다.
/// 그때까지는 보관하지 않고, 화면에도 보관하지 않는다고 안내한다.
class _NotReadyStorage implements GuestStorage {
  const _NotReadyStorage();

  @override
  bool get isAvailable => false;

  @override
  Future<String?> read() async => null;

  @override
  Future<void> write(String text) async {}

  @override
  Future<void> delete() async {}
}
