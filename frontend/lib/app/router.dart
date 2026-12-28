import 'package:go_router/go_router.dart';

import '../screens/not_found_screen.dart';
import '../screens/ui_001_home/home_screen.dart';
import '../screens/ui_004_mypage/mypage_rail.dart';
import '../screens/ui_004_mypage/mypage_screen.dart';
import '../screens/ui_033_assistant/assistant_controller.dart';
import '../screens/ui_033_assistant/assistant_screen.dart';
import '../screens/ui_041_chat/recommend_chat_screen.dart';
import '../widgets/app_shell.dart';

/// 화면 4개의 주소. 화면설계서의 경로와 같다.
abstract final class AppRoutes {
  static const home = '/';
  static const recommend = '/chat/recommend';
  static const assistant = '/chat/assistant';
  static const mypage = '/mypage';
  static const mypageAlerts = '/mypage?tab=alerts';
  static const mypageProfile = '/mypage?tab=profile';
  static const assistantPolicyList = '/chat/assistant?topic=policy';

  /// 추천 카드에서 그 동네의 상세를 볼 때. 상세는 마이페이지 한 곳에서만 보여 준다.
  static String mypageRegion(String admCode) =>
      Uri(path: mypage, queryParameters: {'region': admCode}).toString();

  /// 추천 카드에서 정책 화면으로 갈 때. 누른 동네의 번호를 함께 넘긴다(결정 20번).
  static String assistantPolicy(String itemId) => Uri(
    path: assistant,
    queryParameters: {'topic': 'policy', 'item': itemId},
  ).toString();
}

GoRouter createRouter({String? initialLocation}) => GoRouter(
  initialLocation: initialLocation,
  errorBuilder: (context, state) =>
      AppShell(location: state.uri.path, child: const NotFoundScreen()),
  routes: [
    ShellRoute(
      builder: (context, state, child) =>
          AppShell(location: state.uri.path, child: child),
      routes: [
        GoRoute(
          path: AppRoutes.home,
          pageBuilder: (context, state) =>
              const NoTransitionPage(child: HomeScreen()),
        ),
        GoRoute(
          path: AppRoutes.recommend,
          pageBuilder: (context, state) =>
              const NoTransitionPage(child: RecommendChatScreen()),
        ),
        GoRoute(
          path: AppRoutes.assistant,
          pageBuilder: (context, state) => NoTransitionPage(
            child: AssistantScreen(
              task: HelpTask.of(state.uri.queryParameters['topic']),
              itemId: state.uri.queryParameters['item'],
            ),
          ),
        ),
        GoRoute(
          path: AppRoutes.mypage,
          pageBuilder: (context, state) => NoTransitionPage(
            child: MypageScreen(
              tab: MypageTab.of(state.uri.queryParameters['tab']),
              admCode: state.uri.queryParameters['region'],
            ),
          ),
        ),
      ],
    ),
  ],
);
