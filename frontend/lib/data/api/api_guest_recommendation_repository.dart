import '../models/conditions.dart';
import '../models/recommendation.dart';
import '../repositories.dart';
import 'api_client.dart';
import 'recommendation_mapper.dart';

const missingDestinationMessage = '출근하는 곳을 목록에서 다시 골라 주세요.';
const missingCoordinatesMessage = '출근하는 곳의 위치를 찾지 못했어요. 목록에서 다시 골라 주세요.';
const missingCommuteMessage = '희망 통근시간을 골라 주세요.';
const missingDepositMessage = '최대 보증금을 적어 주세요.';
const missingRentMessage = '최대 월세를 적어 주세요.';
const missingHousingMessage = '집 종류를 골라 주세요.';

const _housingCodes = {
  '오피스텔': 'OFFICETEL',
  '빌라': 'MULTI_FAMILY',
  '단독·다가구': 'DETACHED',
  '아파트': 'APARTMENT',
};

const _districtCodes = {
  '종로구': '11110',
  '중구': '11140',
  '용산구': '11170',
  '성동구': '11200',
  '광진구': '11215',
  '동대문구': '11230',
  '중랑구': '11260',
  '성북구': '11290',
  '강북구': '11305',
  '도봉구': '11320',
  '노원구': '11350',
  '은평구': '11380',
  '서대문구': '11410',
  '마포구': '11440',
  '양천구': '11470',
  '강서구': '11500',
  '구로구': '11530',
  '금천구': '11545',
  '영등포구': '11560',
  '동작구': '11590',
  '관악구': '11620',
  '서초구': '11650',
  '강남구': '11680',
  '송파구': '11710',
  '강동구': '11740',
};

/// 서버가 받는 시설만. 쇼핑은 아직 받지 않는다.
const _facilityCodes = {
  '스터디카페': 'study_cafe',
  '서점': 'bookstore',
  '학원': 'academy',
  '병원': 'hospital',
  '약국': 'pharmacy',
  '운동시설': 'fitness',
  '마트': 'mart',
  '세탁': 'laundry',
  '편의점': 'convenience_store',
  '오락시설': 'entertainment',
  '음식점': 'restaurant',
  '카페': 'cafe',
  '동물병원': 'animal_hospital',
  '주유소': 'gas_station',
};

/// 비회원 추천만 서버에 보내고, 회원은 받아 둔 가짜 저장소에 넘긴다.
class ApiGuestRecommendationRepository implements RecommendationRepository {
  ApiGuestRecommendationRepository({
    required this.client,
    required this.places,
    required this.memberRecommendations,
    required this.isMember,
  });

  final ApiClient client;
  final PlaceRepository places;
  final RecommendationRepository memberRecommendations;
  final bool Function() isMember;
  int _sequence = 0;

  /// 회원은 가짜 저장소가 단계를 알려 주고, 비회원 서버는 알려 주지 않는다.
  @override
  bool get reportsStages => isMember();

  @override
  Future<RecommendationResult> recommend(
    RecommendRequest request,
    Weights weights, {
    void Function(RecommendStage stage)? onStage,
  }) async {
    if (isMember()) {
      return memberRecommendations.recommend(
        request,
        weights,
        onStage: onStage,
      );
    }
    // 서버는 진행 단계를 알려 주지 않는다. 기다리는 시간은 넣지 않는다.
    final body = await guestRecommendationBody(request, weights, places);
    final data = await client.post('/guest/recommendations', body);
    return guestRecommendationFromJson(
      data,
      id: 'guest-recommendation-${++_sequence}',
    );
  }
}

/// 화면 조건을 비회원 추천 요청 모양으로 바꾼다. 서버에 없는 이름은 넣지 않는다.
Future<Map<String, dynamic>> guestRecommendationBody(
  RecommendRequest request,
  Weights weights,
  PlaceRepository places,
) async {
  final destination = request.destination;
  if (destination == null || destination.isEmpty) {
    throw const DataException(missingDestinationMessage);
  }
  if (request.commuteLimitMinutes == null) {
    throw const DataException(missingCommuteMessage);
  }
  if (request.depositMaxWon == null) {
    throw const DataException(missingDepositMessage);
  }
  if (request.rentMaxWon == null) {
    throw const DataException(missingRentMessage);
  }

  final found = await places.search(destination);
  Place? match;
  for (final place in found) {
    if (place.name == destination) {
      match = place;
      break;
    }
  }
  final latitude = match?.latitude;
  final longitude = match?.longitude;
  if (latitude == null || longitude == null) {
    throw const DataException(missingCoordinatesMessage);
  }

  final housingTypes = [
    for (final name
        in request.housingTypes.isEmpty ? housingOptions : request.housingTypes)
      ?_housingCodes[name],
  ];
  if (housingTypes.isEmpty) {
    throw const DataException(missingHousingMessage);
  }

  final housing = <String, dynamic>{
    if (request.depositMinWon != null) 'min_deposit': request.depositMinWon,
    'max_deposit': request.depositMaxWon,
    'housing_types': housingTypes,
    'rent_limit_won': request.rentMaxWon,
    if (request.size.min != null) 'min_area_m2': request.size.min,
    if (request.size.max != null) 'max_area_m2': request.size.max,
  };

  final regions = [
    for (final name in request.preferredDistricts)
      if (_districtCodes[name] case final code?)
        {'region_level': 'SIGUNGU', 'region_code': code},
  ];

  final facilityWeight = weights.ratio(ScoreKind.infrastructure);
  return {
    'input': {
      'location': {
        'destination': {'longitude': longitude, 'latitude': latitude},
        'destination_name': destination,
        'max_commute_minutes': request.commuteLimitMinutes,
        if (regions.isNotEmpty) 'region_selections': regions,
      },
      'housing': housing,
    },
    'weights': {
      'housing_cost_weight': weights.ratio(ScoreKind.housing),
      'commute_weight': weights.ratio(ScoreKind.commute),
      'facility_weight': facilityWeight,
      if (facilityWeight > 0)
        'facility_weights': _facilityWeights(request.lifeLevels),
    },
  };
}

Map<String, double> _facilityWeights(Map<String, LifeLevel> levels) {
  final weights = <String, double>{};
  for (final MapEntry(key: group, value: names) in facilityGroups.entries) {
    final codes = [for (final name in names) ?_facilityCodes[name]];
    if (codes.isEmpty) continue;
    final value = switch (levels[group] ?? LifeLevel.normal) {
      LifeLevel.off => 0.0,
      LifeLevel.normal => 1 / 6,
      LifeLevel.high => 1 / codes.length,
    };
    for (final code in codes) {
      weights[code] = value;
    }
  }
  return weights;
}
