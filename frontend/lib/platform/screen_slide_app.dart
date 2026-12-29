import 'package:material_ui/material_ui.dart';

/// 앱은 스크롤을 움직여도 끊기지 않으므로 맡기지 않는다. 늘 false를 준다.
Future<bool> slideScreen({
  required double distance,
  required double headerHeight,
  required Duration duration,
  required Cubic curve,
  required VoidCallback jump,
}) async => false;
