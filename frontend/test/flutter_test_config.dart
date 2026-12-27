import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// 테스트에서도 실제 글꼴로 재야 글자가 넘치는 문제를 제대로 찾는다.
Future<void> testExecutable(FutureOr<void> Function() testMain) async {
  TestWidgetsFlutterBinding.ensureInitialized();
  final loader = FontLoader('Pretendard');
  for (final name in ['Regular', 'Bold', 'ExtraBold']) {
    final bytes = File('assets/fonts/Pretendard-$name.otf').readAsBytesSync();
    loader.addFont(Future.value(ByteData.sublistView(bytes)));
  }
  await loader.load();
  await testMain();
}
