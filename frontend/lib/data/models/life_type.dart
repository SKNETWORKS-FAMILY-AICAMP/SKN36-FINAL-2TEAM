import 'conditions.dart';

/// 생활유형 가중치 표의 일곱 분류 순서.
const lifeCategoryOrder = [
  '교육·자기계발',
  '의료·건강',
  '생활편의',
  '여가·문화',
  '음식점·카페',
  '반려동물',
  '차량',
];

/// 생활유형 10종(팀 최종 lifestyle_infra_weights.csv의 7개 그룹, 표시 단위 %).
/// 그림 파일 이름(`assets/images/life_$name.webp`)과 enum 이름은 그대로 두고,
/// 화면 이름과 분류별 가중치 표(%)만 여기 한 곳에서 관리한다.
enum LifeType {
  growth(
    '갓생 호소인',
    '공부·성장형',
    '독립해도 배우는 즐거움을 이어가요.',
    '공부와 자기계발 시설이 가까운 일상을 선호하는 유형이에요.',
    ['스터디카페', '서점', '학원'],
    [50, 5, 10, 5, 20, 5, 5],
  ),
  health(
    '건강한 척척박사',
    '건강관리형',
    '몸을 돌보는 일상을 차근차근 챙겨요.',
    '운동과 병원·약국 같은 건강 시설을 가까이 두고 싶은 유형이에요.',
    ['운동시설', '병원', '약국'],
    [5, 50, 15, 10, 10, 5, 5],
  ),
  convenience(
    '살림하는 야무지',
    '생활편의형',
    '우리 동네에서 필요한 것을 알차게 챙겨요.',
    '장보기와 세탁처럼 매일 하는 살림을 편하게 챙기고 싶은 유형이에요.',
    ['마트', '세탁', '편의점'],
    [5, 10, 50, 5, 20, 5, 5],
  ),
  leisure(
    '놀기 바쁜 어른이',
    '여가·문화형',
    '집 밖에서도 즐거운 일상을 찾아요.',
    '여가와 취미를 즐길 곳과 먹거리가 가까운 동네를 선호하는 유형이에요.',
    ['오락시설', '쇼핑'],
    [5, 5, 10, 50, 20, 5, 5],
  ),
  food(
    '먹고 또 먹는 중',
    '음식점·카페형',
    '맛집과 카페에서 동네의 즐거움을 찾아요.',
    '음식점과 카페를 찾아다니는 즐거움이 일상의 중심인 유형이에요.',
    ['음식점', '카페'],
    [5, 5, 15, 15, 50, 5, 5],
  ),
  pet(
    '월세 내는 집사',
    '반려동물 생활형',
    '반려동물의 생활환경도 함께 살펴봐요.',
    '반려동물 병원과 생활편의 시설을 함께 살피는 유형이에요.',
    ['동물병원'],
    [5, 10, 15, 5, 10, 50, 5],
  ),
  vehicle(
    '걸으면 지는 줄 앎',
    '차량 이동형',
    '이동하기 편한 생활환경을 함께 살펴봐요.',
    '자동차 이동과 관련된 시설 환경을 중요하게 보는 유형이에요.',
    ['주유소'],
    [5, 10, 15, 5, 10, 5, 50],
  ),

  /// 일곱 분류를 똑같이 1/7씩(합계 정확히 100%) 나누는 유형.
  balanced(
    '다 주세요 인간',
    '균형 추구형',
    '다양한 생활의 즐거움을 골고루 챙겨요.',
    '한쪽에 치우치지 않고 여러 생활 시설을 고르게 챙기고 싶은 유형이에요.',
    ['스터디카페', '운동시설', '마트', '음식점', '카페'],
    [],
  ),
  home(
    '집에 붙어사는 인간',
    '집 중심 생활형',
    '집에서 편하게 보내는 시간을 소중히 여겨요.',
    '집 중심의 일상과 가까운 편의점·마트·먹거리를 편하게 느끼는 유형이에요.',
    ['마트', '편의점'],
    [5, 10, 55, 5, 15, 5, 5],
  ),
  rest(
    '생각 없는 감자',
    '느긋한 휴식형',
    '복잡함보다 느긋하고 단순한 생활을 원해요.',
    '기본 편의시설과 가까운 식사·건강 환경만 갖춘 느긋한 일상을 원하는 유형이에요.',
    ['마트', '편의점'],
    [5, 10, 35, 5, 35, 5, 5],
  );

  const LifeType(
    this.label,
    this.subtitle,
    this.motto,
    this.description,
    this.facilities,
    this._rawPercents,
  );

  final String label;
  final String subtitle;
  final String motto;
  final String description;
  final List<String> facilities;
  final List<int> _rawPercents;

  /// 일곱 분류별 가중치(%, 합계 100). [balanced]는 100 / 7씩 똑같이 나눈다.
  Map<String, double> get categoryPercentages => {
    for (final (index, group) in lifeCategoryOrder.indexed)
      group: _rawPercents.isEmpty ? 100 / 7 : _rawPercents[index].toDouble(),
  };

  /// 비중이 30% 이상이라 마이페이지와 요약에서 '중요하게 봄'으로 표시할 분류.
  List<String> get emphasizedGroups => [
    for (final MapEntry(key: group, value: percent)
        in categoryPercentages.entries)
      if (percent >= 30) group,
  ];

  /// 자료가 있는 시설 14종 각각의 비중(합계 1.0).
  /// 한 분류 안의 시설은 똑같이 나누고, 자료가 없는 시설([facilityWithoutData])의 몫은
  /// 같은 분류의 다른 시설이 나눠 갖는다.
  Map<String, double> get facilityWeights {
    final weights = <String, double>{};
    final percents = categoryPercentages;
    for (final group in lifeCategoryOrder) {
      final share = percents[group]! / 100;
      final validFacilities = [
        for (final name in facilityGroups[group]!)
          if (name != facilityWithoutData) name,
      ];
      if (validFacilities.isEmpty) continue;
      final each = share / validFacilities.length;
      for (final name in validFacilities) {
        weights[name] = each;
      }
    }
    return Map.unmodifiable(weights);
  }
}

/// 생활유형을 읽을 때 참고하는 말 한 줄.
class LifeSource {
  const LifeSource(this.kind, this.text);
  final LifeSourceKind kind;
  final String text;
}

enum LifeSourceKind {
  destination('출근 이야기'),
  commute('이동 방식에 대한 대화'),
  housing('집을 고르며 알려 준 생활'),
  facilities('필요한 시설에 대한 대화'),
  priority('동네를 고를 때 중요한 것'),
  note('직접 덧붙인 생활 선호');

  const LifeSourceKind(this.label);
  final String label;
}

class LifeEvidence {
  const LifeEvidence(this.source, this.words);
  final LifeSource source;

  /// 유형을 떠올리게 한 낱말.
  final List<String> words;
}

/// 대화에서 읽은 단일 생활유형과 그 근거.
/// 근거가 부족하면 [type]은 null이고 임의로 짐작하지 않는다.
class LifeReading {
  const LifeReading({this.type, this.evidence = const []});

  final LifeType? type;
  final List<LifeEvidence> evidence;
}
