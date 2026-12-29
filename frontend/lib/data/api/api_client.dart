import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../repositories.dart';
import 'api_envelope.dart';

/// 서버 답을 기다리는 시간. 자동으로 다시 보내지 않는다.
const apiTimeout = Duration(seconds: 10);

/// JSON을 보내고 공통 응답에서 data만 꺼낸다. 토큰은 아직 다루지 않는다.
class ApiClient {
  ApiClient({
    required String baseUrl,
    http.Client? client,
    this.timeout = apiTimeout,
  }) : _baseUrl = baseUrl.endsWith('/')
           ? baseUrl.substring(0, baseUrl.length - 1)
           : baseUrl,
       _client = client ?? http.Client();

  final String _baseUrl;
  final http.Client _client;
  final Duration timeout;

  /// [path]는 `/guest/recommendations`처럼 `/api/v1` 다음부터 적는다.
  Future<Map<String, dynamic>> post(
    String path,
    Map<String, dynamic> body,
  ) async {
    final uri = Uri.parse('$_baseUrl/api/v1$path');
    try {
      final response = await _client
          .post(
            uri,
            headers: const {
              'Content-Type': 'application/json; charset=utf-8',
              'Accept': 'application/json',
            },
            body: jsonEncode(body),
          )
          .timeout(timeout);
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is! Map<String, dynamic>) {
        throw const DataException(unreadableResponseMessage);
      }
      return unwrapEnvelope(decoded);
    } on DataException {
      rethrow;
    } on TimeoutException {
      throw const DataException(requestTimeoutMessage);
    } on FormatException {
      throw const DataException(unreadableResponseMessage);
    } on Object {
      throw const DataException(connectionFailedMessage);
    }
  }
}
