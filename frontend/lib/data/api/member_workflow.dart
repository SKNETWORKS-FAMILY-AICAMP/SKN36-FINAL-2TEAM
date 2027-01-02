import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

import '../repositories.dart';

/// 대화, 설계, 단계는 각자 버전이 다르다. 서버가 돌려준 번호만 다음 요청에 쓴다.
class MemberWorkflowApi implements MemberWorkflowRepository {
  MemberWorkflowApi({required this.lab, required this.baseUrl});
  @override
  final bool lab;
  final String baseUrl;
  String? _access, _job;
  String _design = '', _chat = '';
  int _version = 0, _epoch = 0;
  MemberData _state = {};
  String get _flow => '$_chat/recommendation-workflow';

  @override
  void clear() {
    _epoch++;
    _access = null;
    _job = null;
    _design = _chat = '';
    _version = 0;
    _state = {};
  }

  Future<MemberData> _send(
    String method,
    String path, [
    MemberData? body,
  ]) async {
    final epoch = _epoch;
    final uri = Uri.parse(baseUrl.isEmpty ? Uri.base.origin : baseUrl)
        .resolve('/api/v1$path');
    if (uri.origin != Uri.base.origin ||
        (uri.scheme != 'https' &&
            !['127.0.0.1', 'localhost'].contains(uri.host))) {
      throw StateError('회원 인증은 같은 주소의 웹에서만 사용할 수 있어요.');
    }
    final request = http.Request(method, uri);
    if (path == '/auth/refresh') {
      request.headers['X-Refresh-Transport'] = 'cookie';
    } else {
      if (_access == null) throw StateError('다시 로그인해 주세요.');
      request.headers['Authorization'] = 'Bearer $_access';
    }
    if (body != null) {
      request.headers['Content-Type'] = 'application/json; charset=utf-8';
      request.bodyBytes = utf8.encode(jsonEncode(body));
    }
    final response = await request
        .send()
        .then(http.Response.fromStream)
        .timeout(const Duration(seconds: 30));
    if (epoch != _epoch) throw StateError('종료된 대화예요.');
    if (response.statusCode == 401 || response.statusCode == 403) {
      _access = null;
      throw StateError('회원 로그인이 필요해요. 로그인 후 다시 시작해 주세요.');
    }
    if (response.statusCode == 409) {
      if (method != 'GET' && _chat.isNotEmpty) await refresh();
      throw StateError('조건이 바뀌었어요. 상태를 다시 확인한 뒤 진행해 주세요.');
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw StateError(
        response.statusCode == 422
            ? '입력 조건이나 필수 금액을 확인해 주세요.'
            : '요청을 마치지 못했어요. 서버 상태를 확인해 주세요.',
      );
    }
    return jsonDecode(utf8.decode(response.bodyBytes))['data'] as MemberData;
  }

  @override
  Future<MemberData> start() async {
    clear();
    final login = await _send('POST', '/auth/refresh');
    _access = login['tokens']['access_token'] as String;
    final design = (await _send('POST', '/designs', {
      'title': '독립 조건 설계',
    }))['design'];
    _version = design['version'];
    _design = '/designs/${design['design_id']}';
    final data = await _send('POST', '/chats', {
      'chat_type': 'RECOMMENDATION',
      'design_id': design['design_id'],
    });
    _chat = '/chats/${data['chat']['chat_id']}';
    return refresh();
  }

  @override
  Future<MemberData> refresh() async => _state = await _send('GET', _flow);

  String _uuid() {
    final random = Random.secure();
    return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replaceAllMapped(
      RegExp('[xy]'),
      (m) => (m[0] == 'x' ? random.nextInt(16) : 8 + random.nextInt(4))
          .toRadixString(16),
    );
  }

  @override
  Future<MemberData> message(String text) async {
    final data = await _send('POST', '$_chat/messages', {
      'content': text,
      'client_message_id': _uuid(),
      'context_version': _state['context_version'],
    });
    await refresh();
    return data;
  }

  Future<void> _confirm(MemberData values) async {
    final statuses = <String, String>{};
    for (final entry in values.entries) {
      if (entry.value is Map) {
        for (final field in (entry.value as Map).keys) {
          statuses['${entry.key}.$field'] = 'CONFIRMED';
        }
      } else {
        statuses[entry.key] = 'CONFIRMED';
      }
    }
    await _send('PATCH', '$_chat/context', {
      'version': _state['context_version'],
      'values': values,
      'item_statuses': statuses,
    });
    await refresh();
  }

  Future<void> _update(String part, MemberData body) async {
    final data = await _send(part.isEmpty ? 'PATCH' : 'PUT', '$_design$part', {
      'version': _version,
      ...body,
    });
    _version = part.isEmpty ? data['design']['version'] : data['version'];
  }

  Future<void> _limits() async {
    await _send('POST', '$_design/calculate', {
      'version': _version,
      'mode': 'LIMITS',
    });
    await refresh();
  }

  @override
  Future<void> confirmFinance(MemberData values) async {
    await _confirm(values);
    // 대화에는 지원금을 따로 남기고, 설계에는 합계만 한 번 넣는다.
    await _update('', {
      'monthly_income':
          values['monthly_income'] + (values['monthly_support_won'] ?? 0),
      'savings_goal_won': values['savings_goal_won'],
      if (values['assets'] != null)
        'assets': values['assets'] + (values['one_time_support_won'] ?? 0),
      if (values['emergency_reserve_won'] != null)
        'emergency_reserve_won': values['emergency_reserve_won'],
    });
    await _update('/expenses', {
      'monthly_expenses_won': values['monthly_expenses_won'],
    });
    await _limits();
  }

  @override
  Future<void> confirmHome(MemberData housing, MemberData location) async {
    await _confirm({'housing': housing, 'location': location});
    await _update('/housing-conditions', {'housing': housing});
    await _update('/location', {'location': location});
    // 주거 조건을 바꾸면 설계 번호도 바뀌므로 예전 계산을 재사용하지 않는다.
    await _limits();
    if ((_state['available_actions'] as List).contains('COMPARE_MARKET')) {
      await action('COMPARE_MARKET');
    }
  }

  @override
  Future<MemberData> action(String name, [MemberData fields = const {}]) async {
    if (!(_state['available_actions'] as List).contains(name)) {
      throw StateError('현재 단계에서 가능한 작업을 확인해 주세요.');
    }
    _state = await _send('POST', '$_flow/actions', {
      ...fields,
      'action': name,
      'workflow_version': _state['workflow_version'],
      'context_version': _state['context_version'],
    });
    return _state;
  }

  @override
  Future<void> revision(bool allowOverrun) async {
    final calc = await _send('POST', '$_design/calculate', {
      'version': _version,
      'mode': 'FINAL',
    });
    await _send('POST', '$_design/revisions', {
      'version': _version,
      'calculation_id': calc['calculation_id'],
      'budget_overrun_confirmed': allowOverrun,
    });
  }

  @override
  Future<MemberData> results() async {
    if (_state['recommendation_ready'] != true) {
      throw StateError('생활 유형을 먼저 확정해 주세요.');
    }
    final weights = _state['weights'];
    final epoch = _epoch;
    // 한 번 발급받은 작업 번호를 다시 조회한다. 느리다고 새 작업을 만들지 않는다.
    _job ??= (await _send('POST', '/recommendations', {
      'revision_id': weights['revision_id'],
      'weight_id': weights['weight_id'],
    }))['job']['job_id'];
    for (int i = 0; i < 30 && epoch == _epoch; i++) {
      final status = (await _send(
        'GET',
        '/recommendations/$_job',
      ))['job']['status'];
      if (status == 'SUCCEEDED') {
        return _send('GET', '/recommendations/$_job/items');
      }
      if (['FAILED', 'CANCELLED', 'CANCELED'].contains(status)) {
        throw StateError('추천 작업이 중단됐어요. 다시 시작해 주세요.');
      }
      await Future<void>.delayed(const Duration(seconds: 2));
    }
    throw StateError('계산 중이에요. 잠시 뒤 결과를 다시 확인해 주세요.');
  }
}
