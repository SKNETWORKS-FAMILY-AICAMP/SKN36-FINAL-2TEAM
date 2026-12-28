import 'package:flutter/widgets.dart';

import '../data/repositories.dart';
import '../screens/ui_004_mypage/notice_controller.dart';
import '../screens/ui_033_assistant/assistant_controller.dart';
import '../screens/ui_041_chat/recommend_chat_controller.dart';
import 'auth_controller.dart';

/// 여러 화면이 함께 쓰는 상태를 아래 위젯에 건네준다.
class AppScope extends InheritedWidget {
  const AppScope({
    super.key,
    required this.assistant,
    required this.auth,
    required this.notices,
    required this.recommendChat,
    required this.repositories,
    required super.child,
  });

  final AssistantController assistant;
  final AuthController auth;
  final NoticeController notices;
  final RecommendChatController recommendChat;
  final AppRepositories repositories;

  static AppScope of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AppScope>()!;

  @override
  bool updateShouldNotify(AppScope oldWidget) =>
      recommendChat != oldWidget.recommendChat || auth != oldWidget.auth;
}
