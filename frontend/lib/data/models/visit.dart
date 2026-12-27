enum VisitStage {
  before('가기 전', [
    '방문 시간과 이동 경로를 확인했어요',
    '줄자·필기 도구 등 준비물을 챙겼어요',
    '궁금한 점을 미리 적었어요',
  ]),
  during('보는 중', [
    '수압과 물 빠짐을 확인했어요',
    '누수·곰팡이 흔적을 살펴봤어요',
    '창문·환기·주변 소음을 확인했어요',
    '콘센트·보일러·잠금장치를 확인했어요',
  ]),
  after('본 뒤', [
    '확인하지 못한 항목을 정리했어요',
    '다시 물어볼 질문을 적었어요',
    '추가 확인이 필요한 내용을 정리했어요',
  ]);

  const VisitStage(this.label, this.items);
  final String label;
  final List<String> items;

  VisitStage? get next => index + 1 < values.length ? values[index + 1] : null;
}

enum VisitMark {
  checked('확인함'),
  again('추가 확인 필요'),
  unknown('미확인');

  const VisitMark(this.label);
  final String label;
}

/// 점검표의 한 줄. 단계와 그 안의 차례로 가리킨다.
typedef VisitItem = ({VisitStage stage, int index});

/// 집 한 곳의 점검표.
class VisitSheet {
  const VisitSheet({
    required this.id,
    this.district,
    this.dong,
    this.name = '',
    this.date,
    this.stage = VisitStage.before,
    this.marks = const {},
    this.notes = '',
    this.isDone = false,
  });

  final String id;
  final String? district;
  final String? dong;

  /// 사용자가 붙인 이름. 자세한 주소는 받지 않는다.
  final String name;
  final DateTime? date;
  final VisitStage stage;
  final Map<VisitItem, VisitMark> marks;
  final String notes;
  final bool isDone;

  static final items = <VisitItem>[
    for (final stage in VisitStage.values)
      for (var index = 0; index < stage.items.length; index++)
        (stage: stage, index: index),
  ];

  /// 확인함으로 표시하지 않은 줄.
  List<VisitItem> get left => [
    for (final item in items)
      if (marks[item] != VisitMark.checked) item,
  ];

  String get title {
    final parts = [?dong, if (name.isNotEmpty) name];
    return parts.isEmpty ? '동네를 정하지 않은 집' : parts.join(' · ');
  }

  VisitSheet copyWith({
    VisitStage? stage,
    Map<VisitItem, VisitMark>? marks,
    String? notes,
    bool? isDone,
  }) => VisitSheet(
    id: id,
    district: district,
    dong: dong,
    name: name,
    date: date,
    stage: stage ?? this.stage,
    marks: marks ?? this.marks,
    notes: notes ?? this.notes,
    isDone: isDone ?? this.isDone,
  );
}

extension VisitItemText on VisitItem {
  String get text => stage.items[index];
}
