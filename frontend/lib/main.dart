import 'package:material_ui/material_ui.dart';

import 'app/app.dart';
import 'data/create_repositories.dart';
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
      // 서버 주소가 있으면 추천만 실제 저장소로 바꾼다. 화면 코드는 그대로 둔다.
      repositories: createRepositories(),
      guestSession: guestSession,
    ),
  );
}
