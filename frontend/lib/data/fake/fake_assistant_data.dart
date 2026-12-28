import 'dart:convert';

import 'package:flutter/services.dart';

/// 도우미 챗봇의 예시 자료. 정책과 법 조문은 공식 자료를 쉬운 말로 줄인 것이고
/// 특약 문장은 가상이다. 팀의 자료 검토는 아직 받지 않았다.
class FakeAssistantData {
  Future<Map<String, dynamic>>? _json;

  Future<Map<String, dynamic>> load() => _json ??= _read();

  // rootBundle.loadString은 큰 파일을 다른 일꾼에게 넘겨 테스트에서 끝나지 않는다.
  Future<Map<String, dynamic>> _read() async {
    final bytes = await rootBundle.load('assets/fake/assistant.json');
    return jsonDecode(utf8.decode(Uint8List.sublistView(bytes)))
        as Map<String, dynamic>;
  }
}

/// [이름, 설명]이 짝인 목록.
List<(String, String)> readPairs(Object? rows) => [
  for (final row in rows! as List) (row[0] as String, row[1] as String),
];
