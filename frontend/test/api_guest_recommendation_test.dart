import 'dart:convert';

import 'package:escapehome/data/api/api_client.dart';
import 'package:escapehome/data/api/api_envelope.dart';
import 'package:escapehome/data/api/api_guest_recommendation_repository.dart';
import 'package:escapehome/data/create_repositories.dart';
import 'package:escapehome/data/fake/fake_auth_repository.dart';
import 'package:escapehome/data/fake/fake_place_repository.dart';
import 'package:escapehome/data/fake/fake_recommendation_repository.dart';
import 'package:escapehome/data/models/conditions.dart';
import 'package:escapehome/data/models/life_type.dart';
import 'package:escapehome/data/models/recommendation.dart';
import 'package:escapehome/data/repositories.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

final _request = RecommendRequest(
  destination: '강남역',
  commuteLimitMinutes: 40,
  depositMaxWon: 10000000,
  rentMaxWon: 600000,
  housingTypes: const ['오피스텔', '빌라'],
  size: const SizeRange(min: 20),
  facilities: const ['쇼핑', '병원'],
  preferredDistricts: const ['관악구'],
  facilityWeights: LifeType.health.facilityWeights,
);

const _weights = Weights(housing: 25, commute: 55, infrastructure: 20);

Map<String, dynamic> _successBody({
  List<Map<String, Object?>> items = const [
    {
      'admin_dong_id': '1162054500',
      'dong_name': '테스트 관악 B',
      'district_name': '관악구',
      'total_rank': 2,
      'score': 72.6,
    },
  ],
  String scope = 'SELECTED',
}) => {
  'success': true,
  'data': {
    'lists': [
      {'region_scope': scope, 'list_type': 'DEFAULT', 'items': items},
    ],
    'warnings': [
      {'code': 'FIXTURE_DATA', 'message': '시험용', 'data_status': 'ESTIMATED'},
    ],
  },
  'meta': {'request_id': 'r-1', 'timestamp': '2026-12-29T00:00:00Z'},
};

http.Response _json(Map<String, dynamic> body, [int status = 200]) =>
    http.Response.bytes(
      utf8.encode(jsonEncode(body)),
      status,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

ApiGuestRecommendationRepository _repository(
  MockClient client, {
  bool member = false,
  PlaceRepository places = const FakePlaceRepository(),
  Duration timeout = apiTimeout,
}) {
  final fallback = FakeRecommendationRepository(stageDelay: Duration.zero);
  return ApiGuestRecommendationRepository(
    client: ApiClient(
      baseUrl: 'http://localhost:8000',
      client: client,
      timeout: timeout,
    ),
    places: places,
    memberRecommendations: fallback,
    isMember: () => member,
  );
}

void main() {
  test('비회원 최종 요청은 우선순위 6가지 모두 50·30·20으로 보낸다', () async {
    const keys = {
      ScoreKind.housing: 'housing_cost_weight',
      ScoreKind.commute: 'commute_weight',
      ScoreKind.infrastructure: 'facility_weight',
    };
    for (final first in keys.keys) {
      for (final second in keys.keys.where((key) => key != first)) {
        final third = keys.keys.singleWhere((k) => k != first && k != second);
        final order = [first, second, third];
        final body = await guestRecommendationBody(
          _request,
          Weights.fromPriorities(order),
          const FakePlaceRepository(),
        );
        expect(
          [for (final k in order) body['weights'][keys[k]]],
          [0.5, 0.3, 0.2],
        );
      }
    }
  });

  test('조건이 서버 요청 모양으로 바뀌고 쇼핑은 빠진다', () async {
    late Map<String, dynamic> sent;
    final repository = _repository(
      MockClient((request) async {
        expect(request.url.path, '/api/v1/guest/recommendations');
        sent = jsonDecode(request.body) as Map<String, dynamic>;
        return _json(_successBody());
      }),
    );

    await repository.recommend(_request, _weights);

    expect(sent.keys, ['input', 'weights']);
    final input = sent['input'] as Map<String, dynamic>;
    expect(input.keys, ['location', 'housing']);
    expect(input['location'], {
      'destination': {'longitude': 127.028, 'latitude': 37.498},
      'destination_name': '강남역',
      'max_commute_minutes': 40,
      'region_selections': [
        {'region_level': 'SIGUNGU', 'region_code': '11620'},
      ],
    });
    expect(input['housing'], {
      'max_deposit': 10000000,
      'housing_types': ['OFFICETEL', 'MULTI_FAMILY'],
      'rent_limit_won': 600000,
      'min_area_m2': 20.0,
    });
    expect(input.containsKey('income'), isFalse);
    final weights = sent['weights'] as Map<String, dynamic>;
    expect(weights['housing_cost_weight'], 0.25);
    expect(weights['commute_weight'], 0.55);
    expect(weights['facility_weight'], 0.2);
    final facilities = weights['facility_weights'] as Map<String, dynamic>;
    expect(facilities.containsKey('shopping'), isFalse);
    // TYPE_02의 교육 5%, 건강 50%를 기존 요청 변환기가 직렬화하는지 확인한다.
    expect(facilities['study_cafe'], closeTo(0.05 / 3, 1e-9));
    expect(facilities['hospital'], closeTo(0.50 / 3, 1e-9));
    expect(facilities['entertainment'], closeTo(0.10, 1e-9));
    expect(facilities['animal_hospital'], closeTo(0.05, 1e-9));
    expect(facilities['gas_station'], closeTo(0.05, 1e-9));
    final sum = facilities.values.cast<num>().fold<double>(
      0,
      (acc, v) => acc + v.toDouble(),
    );
    expect(sum, closeTo(1.0, 1e-9));
  });

  test('집 종류를 비우면 네 가지를 모두 보낸다', () async {
    late Map<String, dynamic> sent;
    final repository = _repository(
      MockClient((request) async {
        sent = jsonDecode(request.body) as Map<String, dynamic>;
        return _json(_successBody());
      }),
    );
    await repository.recommend(
      const RecommendRequest(
        destination: '강남역',
        commuteLimitMinutes: 40,
        depositMaxWon: 10000000,
        rentMaxWon: 600000,
      ),
      _weights,
    );
    expect(((sent['input'] as Map)['housing'] as Map)['housing_types'], [
      'OFFICETEL',
      'MULTI_FAMILY',
      'DETACHED',
      'APARTMENT',
    ]);
  });

  test('성공하면 서버 순위를 그대로 두고 시험용 표시를 남긴다', () async {
    final result = await _repository(
      MockClient((_) async => _json(_successBody())),
    ).recommend(_request, _weights);
    expect(result.ranked, hasLength(1));
    expect(result.ranked.single.itemId, '1162054500');
    expect(result.ranked.single.overallRank, 2);
    expect(result.ranked.single.totalScore, 72.6);
    expect(result.ranked.single.detail, isNull);
    expect(result.usesFixtureData, isTrue);
    expect(result.id, isNotEmpty);
  });

  test('서버 추천은 진행 단계를 알리지 않는다', () async {
    final stages = <RecommendStage>[];
    final repository = _repository(
      MockClient((_) async => _json(_successBody())),
    );
    expect(repository.reportsStages, isFalse);
    await repository.recommend(_request, _weights, onStage: stages.add);
    expect(stages, isEmpty);
  });

  test('맞는 동네가 없으면 빈 결과다', () async {
    final result = await _repository(
      MockClient((_) async => _json(_successBody(items: const []))),
    ).recommend(_request, _weights);
    expect(result.ranked, isEmpty);
    expect(result.usesFixtureData, isTrue);
  });

  test('서울 전체 결과도 목록으로 읽는다', () async {
    final result = await _repository(
      MockClient(
        (_) async => _json(
          _successBody(
            scope: 'SEOUL',
            items: const [
              {
                'admin_dong_id': '1111051500',
                'dong_name': '청운효자동',
                'district_name': '종로구',
                'total_rank': 1,
                'score': 80.0,
              },
            ],
          ),
        ),
      ),
    ).recommend(_request, _weights);
    expect(result.ranked.single.district, '종로구');
  });

  test('422와 429는 서버 문구 대신 안내 말로 바꾼다', () async {
    Future<void> fail(String code, int status, String message) async {
      final repository = _repository(
        MockClient(
          (_) async => _json({
            'success': false,
            'error': {'code': code, 'message': '서버가 준 말', 'details': []},
          }, status),
        ),
      );
      expect(
        repository.recommend(_request, _weights),
        throwsA(
          isA<DataException>()
              .having((e) => e.code, 'code', code)
              .having((e) => e.message, 'message', message)
              .having((e) => e.message, 'message', isNot(contains('서버가 준 말'))),
        ),
      );
    }

    await fail('INVALID_INPUT', 422, messageForApiCode('INVALID_INPUT'));
    await fail('RATE_LIMITED', 429, '요청이 많아요. 1분쯤 뒤에 다시 시도해 주세요.');
  });

  test('연결 실패, 시간 초과, 깨진 JSON도 실패로 알린다', () async {
    expect(
      _repository(
        MockClient((_) async => throw http.ClientException('offline')),
      ).recommend(_request, _weights),
      throwsA(
        isA<DataException>().having(
          (e) => e.message,
          'message',
          connectionFailedMessage,
        ),
      ),
    );
    expect(
      _repository(
        MockClient((_) async {
          await Future<void>.delayed(const Duration(milliseconds: 40));
          return _json(_successBody());
        }),
        timeout: const Duration(milliseconds: 10),
      ).recommend(_request, _weights),
      throwsA(
        isA<DataException>().having(
          (e) => e.message,
          'message',
          requestTimeoutMessage,
        ),
      ),
    );
    expect(
      _repository(MockClient((_) async => http.Response('not-json', 200)))
          .recommend(_request, _weights),
      throwsA(
        isA<DataException>().having(
          (e) => e.message,
          'message',
          unreadableResponseMessage,
        ),
      ),
    );
  });

  test('좌표가 없거나 보증금·월세가 비면 서버를 부르지 않는다', () async {
    var called = 0;
    final client = MockClient((_) async {
      called++;
      return _json(_successBody());
    });
    final noPoint = _repository(client, places: const _PlacesWithoutPoint());
    expect(
      noPoint.recommend(_request, _weights),
      throwsA(isA<DataException>()),
    );
    expect(
      _repository(client).recommend(
        const RecommendRequest(
          destination: '강남역',
          commuteLimitMinutes: 40,
          rentMaxWon: 600000,
        ),
        _weights,
      ),
      throwsA(isA<DataException>()),
    );
    expect(
      _repository(client).recommend(
        const RecommendRequest(
          destination: '강남역',
          commuteLimitMinutes: 40,
          depositMaxWon: 10000000,
        ),
        _weights,
      ),
      throwsA(isA<DataException>()),
    );
    await pumpEventQueue();
    expect(called, 0);
  });

  test('회원이면 가짜 저장소로 간다', () async {
    var called = 0;
    final result = await _repository(
      MockClient((_) async {
        called++;
        return _json(_successBody());
      }),
      member: true,
    ).recommend(_request, _weights);
    expect(called, 0);
    expect(result.ranked, isNotEmpty);
    expect(result.ranked.first.detail, isNull);
  });

  test('주소가 없으면 추천도 가짜 저장소다', () {
    expect(
      createRepositories().recommendation,
      isA<FakeRecommendationRepository>(),
    );
    expect(createRepositories().places, isA<FakePlaceRepository>());
    expect(createRepositories().auth, isA<FakeAuthRepository>());
  });
}

class _PlacesWithoutPoint implements PlaceRepository {
  const _PlacesWithoutPoint();

  @override
  Future<List<Place>> search(String text) async => [
    const Place('강남역', '지하철역 · 강남구'),
  ];
}
