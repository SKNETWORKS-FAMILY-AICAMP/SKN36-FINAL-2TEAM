import 'dart:convert';

import 'package:escapehome/data/api/api_client.dart';
import 'package:escapehome/data/api/budget_lab.dart';
import 'package:escapehome/data/models/recommendation.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:escapehome/screens/ui_041_chat/region_reason.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

RecommendedRegion sample(
  String name,
  double minutes,
  double housing,
  double commute, {
  bool verified = true,
}) => RecommendedRegion(
  itemId: name,
  admCode: name,
  district: '예시',
  name: name,
  overallRank: 1,
  totalScore: housing + commute + 15,
  detail: RegionDetail(
    scores: const {},
    contributions: {
      ScoreKind.housing: housing,
      ScoreKind.commute: commute,
      ScoreKind.infrastructure: 15,
    },
    eligible: true,
    matchingTrades: 20,
    commute: CommuteInfo(
      verified: verified,
      points: const [],
      averageMinutes: minutes,
    ),
    facilities: const [],
  ),
);

void main() {
  test('더 오래 걸리는 동의 점수 차이를 검증하고 미확인 경로는 비교하지 않는다', () {
    final far = sample('가동', 50, 45, 18);
    final near = sample('나동', 30, 34, 24);
    final text = commuteTradeoff(far, near)!;
    expect(text, contains('20분'));
    expect(text, contains('5.0점'));
    expect(text, contains('주거비 +11.0점'));
    expect(text, contains('통근 -6.0점'));
    expect(commuteTradeoff(near, far), isNull);
    expect(
      commuteTradeoff(far, sample('다동', 25, 30, 24, verified: false)),
      isNull,
    );
  });
  test('서버의 잘못된 결과는 계산 완료로 표시하지 않는다', () async {
    final api = ApiBudgetLab(
      ApiClient(
        baseUrl: 'http://localhost',
        client: MockClient((r) async {
          expect(r.url.path, '/api/v1/lab/budget-turn');
          expect(jsonDecode(r.body)['action'], 'confirm');
          return http.Response('{"success":true,"data":{"budget":{}}}', 200);
        }),
      ),
    );
    await expectLater(
      api.send('확인', {}, confirm: true),
      throwsA(isA<DataException>()),
    );
  });
}
