import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/seoul_map.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/seoul_map/map_camera.dart';
import '../../widgets/seoul_map/map_legend.dart';
import '../../widgets/seoul_map/map_scene.dart';
import '../../widgets/seoul_map/seoul_map_view.dart';
import 'recommend_chat_controller.dart';

/// 희망 통근을 넘어 뺀 동을 목록이나 지도로 본다.
class ExcludedRegions extends StatefulWidget {
  const ExcludedRegions({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  State<ExcludedRegions> createState() => _ExcludedRegionsState();
}

class _ExcludedRegionsState extends State<ExcludedRegions> {
  final _camera = MapCamera();
  Future<(SeoulMap, MapSpot)>? _map;
  bool _showsMap = false;

  int get _limit => widget.chat.answers.commuteMinutes!;

  @override
  void dispose() {
    _camera.dispose();
    super.dispose();
  }

  void _pick(bool showsMap) {
    final maps = AppScope.of(context).repositories.map;
    setState(() {
      _showsMap = showsMap;
      if (showsMap) {
        _map ??= (
          maps.seoul(),
          maps.spotOf(widget.chat.answers.destination!),
        ).wait;
      }
    });
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Row(
        children: [
          for (final (name, isMap) in [('목록', false), ('지도', true)])
            Padding(
              padding: const EdgeInsets.only(right: 8),
              child: ChoiceChip(
                label: Text(name),
                selected: _showsMap == isMap,
                onSelected: (_) => _pick(isMap),
              ),
            ),
        ],
      ),
      const SizedBox(height: 10),
      if (_showsMap) _buildMap() else ..._buildList(),
    ],
  );

  List<Widget> _buildList() {
    final near = <Widget>[];
    final far = <Widget>[];
    for (final region in widget.chat.excludedRegions) {
      final minutes = region.detail?.commute.averageMinutes;
      if (minutes == null) continue;
      (minutes <= _limit + mapStepMinutes ? near : far).add(
        ValueRow(
          '${region.district} ${region.name}',
          '평균 ${minutes.round()}분 · ${(minutes - _limit).ceil()}분 길어요',
        ),
      );
    }
    return [
      for (final (title, rows) in [
        ('$mapStepMinutes분까지 더 걸림', near),
        ('$mapStepMinutes분 넘게 더 걸림', far),
      ])
        if (rows.isNotEmpty) ...[
          const SizedBox(height: 8),
          KoText(
            '$title ${rows.length}곳',
            style: const TextStyle(
              fontWeight: FontWeight.w800,
              color: AppColors.ink,
            ),
          ),
          ...rows,
        ],
    ];
  }

  Widget _buildMap() => FutureBuilder(
    future: _map,
    builder: (context, snapshot) {
      if (snapshot.hasError) {
        return const Padding(
          padding: EdgeInsets.all(30),
          child: KoText('지도를 불러오지 못했어요. 목록으로 봐 주세요.'),
        );
      }
      final data = snapshot.data;
      if (data == null) {
        return const SizedBox(
          height: 460,
          child: Center(child: Text('지도를 불러오고 있어요')),
        );
      }
      final (map, goal) = data;
      final content = MapContent(
        map: map,
        goal: goal,
        entries: mapEntriesOf(
          map,
          widget.chat.result!,
          widget.chat.visibleRegions,
          _limit,
        ),
      );
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            height: MediaQuery.sizeOf(context).width < Breakpoints.mobile
                ? 340
                : 500,
            child: SeoulMapView(
              content: content,
              camera: _camera,
              label: '통근시간으로 색칠한 서울 지도. 화살표로 옮기고 더하기, 빼기로 크기를 바꿔요. 같은 내용이 목록에 있어요.',
            ),
          ),
          const SizedBox(height: 10),
          const KoText(
            '동을 누르면 이름과 통근시간이 나와요. 끌어서 옮기고, 휠이나 + 버튼으로 키워요.',
            style: smallMuted,
          ),
          const SizedBox(height: 8),
          MapLegend(content: content, limit: _limit, showsCount: true),
          const SizedBox(height: 8),
          const KoText(
            '동 경계: 통계청 SGIS, 2025년 6월. 강·공원: © OpenStreetMap 기여자.',
            style: TextStyle(fontSize: 12, color: AppColors.muted),
          ),
        ],
      );
    },
  );
}
