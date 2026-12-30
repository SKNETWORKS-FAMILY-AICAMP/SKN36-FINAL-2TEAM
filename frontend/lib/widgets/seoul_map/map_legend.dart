import 'package:material_ui/material_ui.dart';

import '../../app/map_look.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../data/models/seoul_map.dart';
import 'map_scene.dart';

/// 희망 시간보다 이만큼(분) 넘게 더 걸리는 동은 다른 색으로 나눈다.
const mapStepMinutes = 15;

MapKind commuteKind(double? minutes, int limit) => minutes == null
    ? MapKind.unknown
    : minutes <= limit
    ? MapKind.inside
    : minutes <= limit + mapStepMinutes
    ? MapKind.overNear
    : MapKind.overFar;

/// 추천 결과를 지도에 색칠할 동으로 바꾼다. [shown]은 화면에 순위로 보인 동이다.
Map<int, DongEntry> mapEntriesOf(
  SeoulMap map,
  RecommendationResult result,
  List<RecommendedRegion> shown,
  int limit,
) {
  final entries = <int, DongEntry>{};
  void add(RecommendedRegion region, [int? rank]) {
    final index = map.indexOf(region.district, region.name);
    if (index < 0) return;
    final average = region.detail?.commute.averageMinutes;
    final minutes = average?.round();
    entries[index] = DongEntry(
      rank == null ? commuteKind(average, limit) : MapKind.top,
      [
        if (rank != null) '$rank위',
        if (minutes == null) '통근시간 확인 어려움' else '평균 통근 $minutes분',
        if (minutes != null && minutes > limit) '${minutes - limit}분 더 걸려요',
      ].join(' · '),
      rank: rank,
    );
  }

  [...result.ranked, ...result.excluded, ...result.unverified].forEach(add);
  for (final (index, region) in shown.indexed) {
    add(region, index + 1);
  }
  return entries;
}

/// 지도 색의 뜻. [vertical]이면 오른쪽 설명 칸의 세로 목록으로 보여 준다(번호 17).
class MapLegend extends StatelessWidget {
  const MapLegend({
    super.key,
    required this.content,
    required this.limit,
    this.showsCount = false,
    this.vertical = false,
    this.showsMissingDong = false,
  });

  final MapContent content;
  final int limit;
  final bool showsCount;
  final bool vertical;
  final bool showsMissingDong;

  @override
  Widget build(BuildContext context) {
    final names = {
      MapKind.top: '추천 동네',
      MapKind.inside: '희망 $limit분 안',
      MapKind.overNear: '$mapStepMinutes분까지 더 걸림',
      MapKind.overFar: '$mapStepMinutes분 넘게 더 걸림',
      MapKind.unknown: '확인 어려움',
    };
    int count(MapKind kind) =>
        content.entries.values.where((entry) => entry.kind == kind).length;
    final missingCount = content.map.dongs.length - content.entries.length;
    final keys = <Widget>[
      _Key(content.goal.name, _box(MapLook.pin)),
      for (final MapEntry(key: kind, value: name) in names.entries)
        if (count(kind) > 0)
          _Key(
            showsCount ? '$name ${count(kind)}곳' : name,
            _box(
              MapLook.of(kind),
              line: kind == MapKind.top ? MapLook.topLine : null,
            ),
          ),
      if (showsMissingDong && missingCount > 0)
        _Key('이번 예시에 없는 동', _box(MapLook.land, line: MapLook.border)),
      if (content.focus != null) ...[
        _Key(
          '지하철역',
          Container(
            width: 12,
            height: 12,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              border: Border.all(color: MapLook.stationLine, width: 2),
            ),
          ),
        ),
        _Key('고른 길(노선 색)', _bar(MapLook.line('2호선', isRail: true))),
        _Key('다른 길', _bar(MapLook.otherRoute)),
      ],
    ];
    if (vertical) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final item in keys)
            Padding(padding: const EdgeInsets.only(bottom: 6), child: item),
        ],
      );
    }
    return Wrap(spacing: 16, runSpacing: 6, children: keys);
  }

  Widget _box(Color color, {Color? line}) => Container(
    width: 14,
    height: 14,
    decoration: BoxDecoration(
      color: color,
      borderRadius: BorderRadius.circular(3),
      border: line == null ? null : Border.all(color: line, width: 1.5),
    ),
  );

  Widget _bar(Color color) => Container(
    width: 22,
    height: 4,
    decoration: BoxDecoration(
      color: color,
      borderRadius: BorderRadius.circular(2),
    ),
  );
}

class _Key extends StatelessWidget {
  const _Key(this.name, this.mark);
  final String name;
  final Widget mark;

  @override
  Widget build(BuildContext context) => Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      mark,
      const SizedBox(width: 7),
      Flexible(
        child: Text(
          name,
          style: const TextStyle(fontSize: 13, color: AppColors.text),
        ),
      ),
    ],
  );
}
