import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../data/guest_session.dart';
import '../data/repositories.dart';
import '../screens/ui_004_mypage/notice_controller.dart';
import '../screens/ui_033_assistant/assistant_controller.dart';
import '../screens/ui_041_chat/recommend_chat_controller.dart';
import 'app_scope.dart';
import 'auth_controller.dart';
import 'router.dart';
import 'theme.dart';

class EscapeHomeApp extends StatefulWidget {
  const EscapeHomeApp({
    super.key,
    required this.repositories,
    required this.guestSession,
    this.initialLocation,
    this.minThinking = const Duration(seconds: 1),
  });

  final AppRepositories repositories;
  final GuestSession guestSession;

  /// 테스트에서 특정 화면부터 열 때 쓴다.
  final String? initialLocation;

  /// 챗봇이 생각하는 모습을 보여 주는 최소 시간.
  final Duration minThinking;

  @override
  State<EscapeHomeApp> createState() => _EscapeHomeAppState();
}

class _EscapeHomeAppState extends State<EscapeHomeApp> {
  // 대화는 화면을 옮겨도 이어지도록 앱이 들고 있는다.
  // 새로고침하거나 나가면 사라지고, 비회원은 [GuestSession]이 보관한 만큼만 되살린다.
  late final _recommendChat = RecommendChatController(
    widget.repositories,
    widget.guestSession,
    minThinking: widget.minThinking,
  );
  late final _assistant = AssistantController(
    widget.repositories,
    _recommendChat,
  );
  late final _notices = NoticeController(widget.repositories.notices);
  late final _auth = AuthController(widget.repositories.auth);
  bool _wasMember = false;
  late final GoRouter _router = createRouter(
    initialLocation: widget.initialLocation,
  );
  late final AppLifecycleListener _lifecycle;

  @override
  void initState() {
    super.initState();
    _wasMember = _auth.isMember;
    _auth.addListener(_onAuthChange);
    _lifecycle = AppLifecycleListener(
      onResume: widget.guestSession.clearIfExpired,
    );
  }

  /// 로그인하면 회원 자료를 불러오고, 로그아웃하거나 탈퇴하면 화면에 남은 것을 지운다.
  /// 추천 조건을 옮길지는 로그인 창이 묻고 직접 부른다.
  void _onAuthChange() {
    if (_auth.isMember == _wasMember) return;
    _wasMember = _auth.isMember;
    if (_wasMember) {
      _assistant.onSignedIn();
      _notices.load();
    } else {
      _assistant.clear();
      _notices.clear();
      _recommendChat.onSignedOut();
    }
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    widget.guestSession.dispose();
    _router.dispose();
    _assistant.dispose();
    _notices.dispose();
    _recommendChat.dispose();
    _auth.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AppScope(
    assistant: _assistant,
    auth: _auth,
    notices: _notices,
    recommendChat: _recommendChat,
    repositories: widget.repositories,
    child: MaterialApp.router(
      title: '본가탈출',
      debugShowCheckedModeBanner: false,
      theme: buildAppTheme(),
      routerConfig: _router,
    ),
  );
}
