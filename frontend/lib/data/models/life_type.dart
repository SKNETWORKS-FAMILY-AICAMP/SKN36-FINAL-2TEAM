/// 생활유형 10종. 말한 생활 선호를 정리해 보여 주는 보조 기능이고,
/// 사용자가 확인한 유형만 생활 분류의 단계에 반영한다.
enum LifeType {
  growth(
    '갓생 꿈나무',
    '공부·성장형',
    '독립해도 배우는 즐거움을 이어가요.',
    '공부와 자기계발을 일상 가까이 두고 싶은 생활 방식이에요.',
    ['스터디카페', '서점', '학원'],
    ['교육·자기계발'],
  ),
  health(
    '건강 챙기는 곰돌이',
    '건강관리형',
    '몸을 돌보는 일상을 차근차근 챙겨요.',
    '운동과 건강 관련 시설을 생활 가까이 두고 싶은 유형이에요.',
    ['운동시설', '병원', '약국'],
    ['의료·건강'],
  ),
  convenience(
    '야무진 살림꾼',
    '생활편의형',
    '우리 동네에서 필요한 것을 알차게 챙겨요.',
    '장보기와 세탁처럼 매일 하는 일을 편하게 챙기고 싶은 생활 방식이에요.',
    ['마트', '세탁', '편의점'],
    ['생활편의'],
  ),
  leisure(
    '놀 줄 아는 토끼',
    '여가·문화형',
    '집 밖에서도 즐거운 일상을 찾아요.',
    '여가와 취미를 즐길 곳이 가까운 동네에 관심이 있어요.',
    ['오락시설', '쇼핑'],
    ['여가·문화'],
  ),
  food(
    '맛집 탐험대장',
    '음식점·카페형',
    '맛집과 카페에서 동네의 즐거움을 찾아요.',
    '음식점과 카페를 찾아가는 일이 일상의 즐거움인 유형이에요.',
    ['음식점', '카페'],
    ['음식점·카페'],
  ),
  pet(
    '집사 만렙',
    '반려동물 생활형',
    '반려동물의 생활환경도 함께 살펴봐요.',
    '반려동물과 관련된 시설과 생활환경에 관심을 두는 유형이에요.',
    ['동물병원'],
    ['반려동물'],
  ),
  vehicle(
    '부릉부릉 자유인',
    '차량 이동형',
    '이동하기 편한 생활환경을 함께 살펴봐요.',
    '자동차 이동과 관련된 생활환경을 중요하게 보는 유형이에요.',
    ['주유소'],
    ['차량'],
  ),

  /// 고르게 보는 유형이라 따로 올리는 분류가 없다.
  balanced(
    '두루두루 만능이',
    '균형 추구형',
    '다양한 생활의 즐거움을 골고루 챙겨요.',
    '한 가지보다 여러 생활 선호를 균형 있게 챙기고 싶다고 말한 유형이에요.',
    ['스터디카페', '운동시설', '마트', '음식점', '카페'],
    [],
  ),
  home(
    '이불 밖은 위험해',
    '집 중심 생활형',
    '집에서 편하게 보내는 시간을 소중히 여겨요.',
    '집 중심의 일상과 가까운 기본 편의시설을 편하게 느끼는 유형이에요.',
    ['마트', '편의점'],
    ['생활편의'],
  ),
  rest(
    '숨만 쉬어도 행복한 감자',
    '느긋한 휴식형',
    '복잡함보다 느긋하고 단순한 생활을 원해요.',
    '필요한 편의시설만 갖춘 단순하고 느긋한 일상을 선호한다고 말한 유형이에요.',
    ['마트', '편의점'],
    ['생활편의'],
  );

  const LifeType(
    this.label,
    this.subtitle,
    this.motto,
    this.description,
    this.facilities,
    this.groups,
  );

  final String label;
  final String subtitle;
  final String motto;
  final String description;
  final List<String> facilities;

  /// 이 유형으로 정하면 '중요해요'로 맞추는 생활 분류.
  final List<String> groups;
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

class LifeCandidate {
  const LifeCandidate(this.type, this.evidence);
  final LifeType type;
  final List<LifeEvidence> evidence;
}

/// 대화에서 읽은 생활유형. 비슷한 후보가 여럿이면 하나로 정하지 않는다.
class LifeReading {
  const LifeReading({this.suggested, this.candidates = const []});

  final LifeType? suggested;

  /// 가까운 순서로 최대 3개.
  final List<LifeCandidate> candidates;

  bool get isMixed => suggested == null && candidates.isNotEmpty;

  List<LifeEvidence> evidenceOf(LifeType type) =>
      candidates.where((c) => c.type == type).firstOrNull?.evidence ?? const [];
}
