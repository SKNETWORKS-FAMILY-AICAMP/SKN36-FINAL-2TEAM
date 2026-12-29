/// 추천 챗봇이 모으는 조건 8가지.
///
/// 값의 형식은 항목마다 정해져 있다.
/// - destination, age: String
/// - commute: int (분)
/// - deposit, rent: int (원). '이만큼까지'라는 뜻이다.
/// - housing, facilities, area: `List<String>`
enum ConditionKey {
  destination('출근하는 곳'),
  commute('희망 통근시간'),
  deposit('최대 보증금'),
  rent('최대 월세'),
  housing('집 종류'),
  facilities('필요한 시설'),
  area('관심 동네'),
  age('나이대');

  const ConditionKey(this.label);
  final String label;
}

/// 조건 한 칸. 값이 없는 것(null)과 0은 다르다.
class ConditionField {
  const ConditionField({
    this.value,
    this.confirmed = false,
    this.deleted = false,
    this.unknown = false,
  });

  final Object? value;

  /// 사용자가 직접 적었거나 확인 카드에서 확인한 값.
  final bool confirmed;

  /// 사용자가 지운 칸. 챗봇이 다시 채우지 않는다.
  final bool deleted;

  /// 물어봤지만 모른다고 했거나 알아듣지 못한 칸.
  final bool unknown;

  bool get hasValue => value != null;

  /// 챗봇이 뽑은 값으로 덮어써도 되는 칸인지.
  bool get acceptsAutoFill => !deleted && !confirmed;
}

const squareMetersPerPyeong = 3.3058;

/// 전용면적 범위(㎡). 한쪽이 null이면 그쪽은 가리지 않는다.
class SizeRange {
  const SizeRange({this.min, this.max});
  static const any = SizeRange();

  final double? min;
  final double? max;

  bool get isAny => min == null && max == null;

  @override
  bool operator ==(Object other) =>
      other is SizeRange && other.min == min && other.max == max;

  @override
  int get hashCode => Object.hash(min, max);
}

/// 실거래 자료의 집 종류 네 가지. 원룸은 크기를 뜻해서 따로 두지 않는다.
const housingOptions = ['오피스텔', '빌라', '단독·다가구', '아파트'];

const housingLabels = {'빌라': '빌라 (연립·다세대)'};

/// 면적 기준이 달라 전용면적과 함께 쓸 수 없는 집 종류(결정 16번).
const housingWithoutSize = '단독·다가구';

const ageOptions = ['19~24세', '25~29세', '30~34세', '35~39세', '40세 이상'];
const jobOptions = ['직장인', '학생', '취업 준비', '프리랜서', '자영업', '기타'];
const householdOptions = ['혼자', '2명', '3명 이상'];

/// 고를 수 있는 희망 통근시간(분). 대화에서 말한 다른 값은 목록에 더해서 보여 준다.
const commuteOptions = [10, 20, 30, 40, 50, 60, 90, 120];

/// 가장 중요한 것을 묻는 질문의 답 세 가지.
const priorityOptions = ['출퇴근이 편한 거요', '주거비가 적게 드는 거요', '생활시설이 가까운 거요'];

/// 요구사항의 생활시설 15종을 묶은 일곱 분류.
const facilityGroups = {
  '교육·자기계발': ['스터디카페', '서점', '학원'],
  '의료·건강': ['병원', '약국', '운동시설'],
  '생활편의': ['마트', '세탁', '편의점'],
  '여가·문화': ['쇼핑', '오락시설'],
  '음식점·카페': ['음식점', '카페'],
  '반려동물': ['동물병원'],
  '차량': ['주유소'],
};

final facilityOptions = [for (final names in facilityGroups.values) ...names];

/// 원본 자료가 정해질 때까지 "자료 부족"으로 두는 시설.
const facilityWithoutData = '쇼핑';

const seoulDistricts = [
  '강남구', '강동구', '강북구', '강서구', '관악구', //
  '광진구', '구로구', '금천구', '노원구', '도봉구', //
  '동대문구', '동작구', '마포구', '서대문구', '서초구', //
  '성동구', '성북구', '송파구', '양천구', '영등포구', //
  '용산구', '은평구', '종로구', '중구', '중랑구',
];

/// 생활 분류를 얼마나 볼지. 화면에는 퍼센트를 내놓지 않는다.
enum LifeLevel {
  off('안 봐요'),
  normal('보통'),
  high('중요해요');

  const LifeLevel(this.label);
  final String label;
}

/// 출근하는 곳을 찾은 결과 한 줄.
class Place {
  const Place(this.name, this.note, {this.latitude, this.longitude});
  final String name;
  final String note;

  /// 좌표를 모르면 null이다. 다른 곳의 값으로 채우지 않는다.
  final double? latitude;
  final double? longitude;
}

/// 추천을 요청할 때 한 번에 보내는 확정 조건(결정 18번).
class RecommendRequest {
  const RecommendRequest({
    this.destination,
    this.commuteLimitMinutes,
    this.depositMinWon,
    this.depositMaxWon,
    this.rentMaxWon,
    this.housingTypes = const [],
    this.size = SizeRange.any,
    this.facilities = const [],
    this.ageBand,
    this.preferredDistricts = const [],
    this.lifeLevels = const {},
  });

  final String? destination;
  final int? commuteLimitMinutes;
  final int? depositMinWon;
  final int? depositMaxWon;
  final int? rentMaxWon;
  final List<String> housingTypes;
  final SizeRange size;
  final List<String> facilities;
  final String? ageBand;
  final List<String> preferredDistricts;

  /// 일곱 분류를 얼마나 볼지. 비어 있으면 모두 보통이다.
  final Map<String, LifeLevel> lifeLevels;
}
