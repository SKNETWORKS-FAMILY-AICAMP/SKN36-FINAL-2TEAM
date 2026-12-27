import '../repositories.dart';

/// 백엔드 공통 응답 `{success, data, meta}`에서 data만 꺼낸다.
/// 실패 응답이면 [DataException]을 던진다.
Map<String, dynamic> unwrapEnvelope(Map<String, dynamic> json) {
  if (json['success'] == true) {
    final data = json['data'];
    if (data is Map<String, dynamic>) return data;
    throw const DataException(unreadableResponseMessage);
  }
  final error = json['error'];
  final code = error is Map<String, dynamic> ? error['code'] as String? : null;
  // 서버 문구를 그대로 보이지 않고, 화면에 쓸 말은 여기서 정한다.
  throw DataException('요청을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요.', code: code);
}
