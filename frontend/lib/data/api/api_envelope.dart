import '../repositories.dart';

/// 연결하지 못했을 때.
const connectionFailedMessage = '서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.';

/// 정해 둔 시간 안에 답이 없을 때.
const requestTimeoutMessage = '응답이 늦어지고 있어요. 잠시 뒤 다시 시도해 주세요.';

/// 서버 오류 코드를 화면에 보여 줄 말로 바꾼다. 서버 문구는 쓰지 않는다.
String messageForApiCode(String? code) => switch (code) {
  'RATE_LIMITED' => '요청이 많아요. 1분쯤 뒤에 다시 시도해 주세요.',
  'INVALID_INPUT' => '입력한 조건을 다시 확인해 주세요.',
  'RECOMMENDATION_TIMEOUT' => '추천 계산이 너무 오래 걸려 멈췄어요. 잠시 뒤 다시 시도해 주세요.',
  _ => '요청을 처리하지 못했어요. 잠시 뒤 다시 시도해 주세요.',
};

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
  throw DataException(messageForApiCode(code), code: code);
}
