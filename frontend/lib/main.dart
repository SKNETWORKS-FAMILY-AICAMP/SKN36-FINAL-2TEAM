import 'package:material_ui/material_ui.dart';

import 'app/app.dart';
import 'data/fake/fake_repositories.dart';
import 'data/guest_session.dart';
import 'platform/guest_storage.dart';
import 'platform/url_strategy.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  configureUrlStrategy();
  final guestSession = GuestSession(createGuestStorage());
  await guestSession.open();
  runApp(
    EscapeHomeApp(
      // 실제 API가 준비되면 이 줄만 바꾼다. 화면 코드는 그대로 둔다.
      repositories: createFakeRepositories(),
      guestSession: guestSession,
    ),
  );
}
