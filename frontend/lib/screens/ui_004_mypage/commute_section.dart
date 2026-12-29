import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/map_look.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../data/models/seoul_map.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/seoul_map/map_camera.dart';
import '../../widgets/seoul_map/map_legend.dart';
import '../../widgets/seoul_map/map_scene.dart';
import '../../widgets/seoul_map/seoul_map_view.dart';
import '../ui_041_chat/commute_view.dart';
import 'analysis_target.dart';

/// 통근·지도. 지도, 출발 지점 목록, 가는 길이 같은 지점을 함께 가리킨다.
class CommuteSection extends StatefulWidget {
  const CommuteSection({super.key, required this.target, required this.region});
  final AnalysisTarget target;
  final RecommendedRegion region;

  @override
  State<CommuteSection> createState() => _CommuteSectionState();
}

typedef _MapData = ({
  SeoulMap map,
  MapSpot goal,
  Map<int, List<CommuteRoute>> routes,
});

class _CommuteSectionState extends State<CommuteSection> {
  final _camera = MapCamera(maxZoom: 60);
  Future<_MapData>? _loading;
  _MapData? _data;
  int? _pointNo;
  int _routeIndex = 0;

  List<CommutePoint> get _points =>
      widget.region.detail?.commute.points
          .where((point) => point.minutes != null)
          .toList() ??
      const [];

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_loading == null) _load();
  }

  @override
  void didUpdateWidget(CommuteSection old) {
    super.didUpdateWidget(old);
    if (old.target.id != widget.target.id ||
        old.region.admCode != widget.region.admCode) {
      _load();
    }
  }

  @override
  void dispose() {
    _camera.dispose();
    super.dispose();
  }

  void _load() {
    _pointNo = _points.firstOrNull?.pointNo;
    _routeIndex = 0;
    final maps = AppScope.of(context).repositories.map;
    final (target, region) = (widget.target, widget.region);
    final job = _loading = () async {
      final (map, goal, routes) = await (
        maps.seoul(),
        maps.spotOf(target.destination),
        maps.routes(region.admCode, target.destination),
      ).wait;
      return (map: map, goal: goal, routes: routes);
    }();
    job.then(
      (data) {
        // 읽는 동안 다른 동네를 골랐으면 버린다.
        if (!mounted || _loading != job) return;
        setState(() => _data = data);
        _showDong();
      },
      onError: (Object _) {
        if (mounted && _loading == job) setState(() => _data = null);
      },
    );
  }

  MapContent _content(_MapData data) => MapContent(
    map: data.map,
    goal: data.goal,
    entries: mapEntriesOf(
      data.map,
      widget.target.item.result,
      widget.target.regions,
      widget.target.limit,
    ),
    focus: MapFocus(
      dong: data.map.indexOf(widget.region.district, widget.region.name),
      points: _points,
      limit: widget.target.limit,
      routes: data.routes,
      pointNo: _pointNo,
      routeIndex: _routeIndex,
    ),
  );

  void _showDong() {
    if (_data case final data?) _camera.fit(_content(data).dongBox!);
  }

  void _showGoal() {
    if (_data case final data?) {
      _camera.fit(_content(data).goalBox!, around: goalPadding);
    }
  }

  bool get _isCloseUp =>
      _data != null && MapScene(_content(_data!), _camera, null).showsPoints;

  void _pickPoint(int pointNo) {
    final wasCloseUp = _isCloseUp;
    setState(() {
      _pointNo = pointNo;
      _routeIndex = 0;
    });
    // 출근지까지 보는 중이면 길이 다 들어오게 다시 맞춘다.
    if (!wasCloseUp) _showGoal();
  }

  void _pickRoute(int index) {
    setState(() => _routeIndex = index);
    if (_isCloseUp) _showGoal();
  }

  @override
  Widget build(BuildContext context) {
    final isWide = MediaQuery.sizeOf(context).width >= Breakpoints.wide;
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final map = Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(height: isMobile ? 398 : 540, child: _buildMap()),
        if (_data case final data?) ...[
          const SizedBox(height: 12),
          MapLegend(content: _content(data), limit: widget.target.limit),
          const SizedBox(height: 16),
          _buildRoutes(data),
        ],
        const SizedBox(height: 10),
        KoText(
          '${widget.region.detail!.isFictional ? '지도와 가는 길은 실제 자료로 만들었고, 출발 지점·시간·거래 수는 가상 값이에요.' : '지도, 가는 길, 시간, 거래 수는 모두 실제 자료로 만들었어요. 출발 지점은 50m 단위로 둥글려 표시해요.'} 길은 2025년 3월 시간표로 계산해서 지금 운행과 다를 수 있어요. 동 경계: 통계청 SGIS, 2025년 6월. 역: 전국 도시광역철도 역사정보, 2026년 7월. 시간표: KTDB. 강·공원·선로·도로: © OpenStreetMap 기여자.',
          style: const TextStyle(
            fontSize: 12,
            height: 1.6,
            color: AppColors.muted,
          ),
        ),
      ],
    );
    final side = _PointList(
      region: widget.region,
      points: _points,
      limit: widget.target.limit,
      stations: _data?.map.stations ?? const [],
      selected: _pointNo,
      onPick: _pickPoint,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const CardLabel('통근 · 지도'),
        const SizedBox(height: 4),
        Wrap(
          alignment: WrapAlignment.spaceBetween,
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 12,
          runSpacing: 10,
          children: [
            CardTitle('${widget.target.destination}까지 얼마나 걸릴까요?'),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton(
                  onPressed: _data == null ? null : _showDong,
                  child: const Text('이 동네 보기'),
                ),
                OutlinedButton(
                  onPressed: _data == null ? null : _showGoal,
                  child: const Text('출근지까지 보기'),
                ),
              ],
            ),
          ],
        ),
        const SizedBox(height: 14),
        if (isWide)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(flex: 7, child: map),
              const SizedBox(width: 26),
              Expanded(flex: 4, child: side),
            ],
          )
        else ...[
          map,
          const SizedBox(height: 22),
          side,
        ],
      ],
    );
  }

  Widget _buildMap() => FutureBuilder(
    future: _loading,
    builder: (context, snapshot) {
      if (_data case final data?) {
        return SeoulMapView(
          content: _content(data),
          camera: _camera,
          label:
              '${widget.region.name}의 출발 지점과 지하철역을 표시한 지도. 화살표로 옮기고 더하기, 빼기로 크기를 바꿔요. 같은 내용이 목록에 있어요.',
          onPoint: _pickPoint,
          isInPage: true,
        );
      }
      return DecoratedBox(
        decoration: BoxDecoration(
          color: MapLook.ground,
          borderRadius: BorderRadius.circular(14),
        ),
        child: Center(
          child: snapshot.hasError
              ? Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    const KoText('지도를 불러오지 못했어요.'),
                    TextButton(
                      onPressed: () => setState(_load),
                      child: const Text('다시 불러오기'),
                    ),
                  ],
                )
              : const Text('지도를 불러오고 있어요'),
        ),
      );
    },
  );

  Widget _buildRoutes(_MapData data) {
    final point = _points.where((p) => p.pointNo == _pointNo).firstOrNull;
    if (point == null) return const SizedBox.shrink();
    final routes = data.routes[_pointNo] ?? const <CommuteRoute>[];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Wrap(
          spacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(
              '${point.letter} 지점에서 가는 길',
              style: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w800,
                color: AppColors.ink,
              ),
            ),
            if (routes.isNotEmpty)
              const Text('누르면 지도에 표시돼요', style: smallMuted),
          ],
        ),
        const SizedBox(height: 8),
        const Divider(color: AppColors.line),
        for (final (index, route) in routes.indexed)
          _RouteRow(
            route: route,
            index: index,
            minutes: point.minutes!,
            selected: index == _routeIndex,
            onTap: () => _pickRoute(index),
          ),
        if (routes.length < 3)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 10),
            child: KoText(
              routes.isEmpty ? '길을 찾지 못했어요.' : '이보다 나은 다른 길은 찾지 못했어요.',
              style: smallMuted,
            ),
          ),
      ],
    );
  }
}

/// 고른 줄은 왼쪽에 초록 띠를 두른다.
class _PickRow extends StatelessWidget {
  const _PickRow({
    required this.selected,
    required this.onTap,
    required this.child,
  });
  final bool selected;
  final VoidCallback onTap;
  final Widget child;

  @override
  Widget build(BuildContext context) => Semantics(
    selected: selected,
    button: true,
    child: Material(
      color: selected ? AppColors.soft : Colors.transparent,
      shape: Border(
        left: BorderSide(
          color: selected ? AppColors.green : Colors.transparent,
          width: 3,
        ),
        bottom: const BorderSide(color: AppColors.line),
      ),
      child: InkWell(
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 50),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
            child: Align(
              alignment: Alignment.centerLeft,
              heightFactor: 1,
              child: child,
            ),
          ),
        ),
      ),
    ),
  );
}

class _RouteRow extends StatelessWidget {
  const _RouteRow({
    required this.route,
    required this.index,
    required this.minutes,
    required this.selected,
    required this.onTap,
  });
  final CommuteRoute route;
  final int index;
  final int minutes;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => _PickRow(
    selected: selected,
    onTap: onTap,
    child: Row(
      children: [
        SizedBox(
          width: 66,
          child: Text(index == 0 ? '최적경로' : '다른 길 $index', style: _bold),
        ),
        Expanded(
          child: route.legs.isEmpty
              ? const Text('걸어서 가요', style: smallMuted)
              : Wrap(
                  spacing: 6,
                  runSpacing: 4,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    for (final (step, leg) in route.legs.indexed) ...[
                      if (step > 0) const Text('›', style: smallMuted),
                      _LineTag(leg),
                      Text(RouteLeg.stopName(leg.from), style: _plain),
                    ],
                    Text(
                      '→ ${RouteLeg.stopName(route.legs.last.to)}',
                      style: _plain,
                    ),
                  ],
                ),
        ),
        const SizedBox(width: 8),
        Text(
          index == 0
              ? '$minutes분'
              : route.extraMinutes <= 1
              ? '비슷해요'
              : '약 ${route.extraMinutes}분 더',
          style: _bold.copyWith(color: AppColors.deepGreen),
        ),
      ],
    ),
  );
}

class _LineTag extends StatelessWidget {
  const _LineTag(this.leg);
  final RouteLeg leg;

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
    decoration: BoxDecoration(
      color: MapLook.line(leg.line, isRail: leg.isRail),
      borderRadius: BorderRadius.circular(6),
    ),
    child: Text(
      leg.label,
      style: TextStyle(
        fontSize: 12.5,
        fontWeight: FontWeight.w700,
        color: MapLook.onLine(leg.isRail ? leg.line : ''),
      ),
    ),
  );
}

class _PointList extends StatelessWidget {
  const _PointList({
    required this.region,
    required this.points,
    required this.limit,
    required this.stations,
    required this.selected,
    required this.onPick,
  });
  final RecommendedRegion region;
  final List<CommutePoint> points;
  final int limit;
  final List<MapStation> stations;
  final int? selected;
  final ValueChanged<int> onPick;

  @override
  Widget build(BuildContext context) {
    final commute = region.detail?.commute;
    final average = commute?.averageMinutes;
    if (commute == null || average == null || points.isEmpty) {
      return const KoText(
        '통근시간 확인 어려움\n길을 찾지 못한 곳이 많아서 시간을 보여 드리지 않아요. 집을 정한 뒤 그 주소로 확인해 주세요.',
        style: warningText,
      );
    }
    final near = {for (final point in points) ?point.stationName};
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text.rich(
          TextSpan(
            text: '${average.round()}',
            style: const TextStyle(
              fontSize: 44,
              height: 1.1,
              fontWeight: FontWeight.w800,
              color: AppColors.deepGreen,
            ),
            children: const [
              TextSpan(
                text: ' 분 · 동 평균',
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w400,
                  color: AppColors.text,
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 6),
        KoText(
          commute.hasFewPoints
              ? '출발 지점이 적어 차이를 알기 어려워요'
              : '가장 빠른 곳 ${commute.minMinutes}분 ~ 가장 느린 곳 ${commute.maxMinutes}분',
          style: _bold,
        ),
        Row(
          children: [
            Flexible(
              child: KoText(
                '출발 지점 ${points.length}곳 · 평일 오전 8:30 기준 · 희망 $limit분',
                style: smallMuted,
              ),
            ),
            IconButton(
              onPressed: () => showCommuteExplanation(context),
              icon: const Icon(Icons.info_outline, size: 19),
              color: AppColors.green,
              tooltip: '통근시간 계산 설명 보기',
            ),
          ],
        ),
        if (commute.hasWideRange)
          Container(
            margin: const EdgeInsets.only(bottom: 10),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            decoration: BoxDecoration(
              color: AppColors.statusWait,
              borderRadius: BorderRadius.circular(8),
            ),
            child: const Text(
              '지점에 따라 차이가 커요',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
                color: AppColors.statusWaitText,
              ),
            ),
          ),
        const Divider(color: AppColors.line),
        for (final point in points)
          _PickRow(
            selected: point.pointNo == selected,
            onTap: () => onPick(point.pointNo),
            child: _pointRow(point),
          ),
        const SizedBox(height: 10),
        const KoText(
          '거래가 많은 곳일수록 평균에 크게 반영돼요. ‘버스 이용’은 가까운 역까지 걸어서 10분이 넘는 곳이에요.',
          style: smallMuted,
        ),
        if (near.isNotEmpty) ...[
          const SizedBox(height: 8),
          KoText(
            '가까운 역: ${[for (final name in near) _stationLine(name)].join(', ')}',
            style: const TextStyle(fontSize: 13, height: 1.55),
          ),
        ],
      ],
    );
  }

  String _stationLine(String name) {
    final station = stations
        .where((s) => stationName(s.name) == stationName(name))
        .firstOrNull;
    return station == null
        ? stationName(name)
        : '${stationName(name)}(${station.lines})';
  }

  Widget _pointRow(CommutePoint point) {
    final isLate = point.minutes! > limit;
    final isOn = point.pointNo == selected;
    return Row(
      children: [
        CircleAvatar(
          radius: 14,
          backgroundColor: isOn ? AppColors.green : AppColors.soft,
          child: Text(
            point.letter,
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w800,
              color: isOn ? Colors.white : AppColors.deepGreen,
            ),
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              KoText(
                '${point.letter} 지점 ${point.stationName == null ? '버스 이용' : '${stationName(point.stationName!)} 근처'}',
                style: _plain.copyWith(fontWeight: FontWeight.w700),
              ),
              KoText(
                '거래 ${point.tradeCount}건${isLate ? ' · 희망보다 ${point.minutes! - limit}분 길어요' : ''}',
                style: const TextStyle(fontSize: 12.5, color: AppColors.muted),
              ),
            ],
          ),
        ),
        Text(
          '${point.minutes}분',
          style: TextStyle(
            fontSize: 17,
            fontWeight: FontWeight.w800,
            color: isLate ? MapLook.late : AppColors.deepGreen,
          ),
        ),
      ],
    );
  }
}

const _plain = TextStyle(fontSize: 13.5, height: 1.4, color: AppColors.text);
const _bold = TextStyle(
  fontSize: 14,
  height: 1.5,
  fontWeight: FontWeight.w700,
  color: AppColors.ink,
);
