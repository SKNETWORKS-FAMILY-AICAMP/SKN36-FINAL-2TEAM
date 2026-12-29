import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../data/models/seoul_map.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/seoul_map/map_camera.dart';
import '../../widgets/seoul_map/map_legend.dart';
import '../../widgets/seoul_map/map_scene.dart';
import '../../widgets/seoul_map/seoul_map_view.dart';
import 'recommend_chat_controller.dart';
import 'region_reason.dart';

/// 추천하지 않은 동을 보여 주는 창. 회원만 연다(결정 13번).
Future<void> showExcludedRegions(
  BuildContext context,
  RecommendChatController chat,
) => showAppDialog<void>(
  context,
  title: chat.excludedRegions.isEmpty && chat.shorterRegions.isEmpty
      ? '통근시간 지도'
      : '다른 동네는 왜 빠졌나요?',
  maxWidth: 860,
  keepsHeight: true,
  children: [ExcludedRegions(chat: chat)],
);

enum _View {
  /// 희망 통근을 넘어 뺀 동.
  over,

  /// 통근은 더 짧은데 순위가 낮은 동.
  shorter,
  map,
}

/// 뺀 동과 순위가 낮은 동을 목록이나 지도로 보고, 까닭을 안다.
class ExcludedRegions extends StatefulWidget {
  const ExcludedRegions({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  State<ExcludedRegions> createState() => _ExcludedRegionsState();
}

class _ExcludedRegionsState extends State<ExcludedRegions> {
  final _camera = MapCamera();
  Future<(SeoulMap, MapSpot)>? _map;
  late _View _view;

  /// 지도에서 누른 동. [SeoulMap.dongs]의 순서다.
  int? _picked;

  RecommendChatController get _chat => widget.chat;
  int get _limit => _chat.answers.commuteMinutes!;

  @override
  void initState() {
    super.initState();
    _view = _chat.excludedRegions.isEmpty ? _View.map : _View.over;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_view == _View.map) _loadMap();
  }

  @override
  void dispose() {
    _camera.dispose();
    super.dispose();
  }

  void _loadMap() {
    final maps = AppScope.of(context).repositories.map;
    _map ??= (maps.seoul(), maps.spotOf(_chat.answers.destination!)).wait;
  }

  void _show(_View view) => setState(() {
    _view = view;
    _picked = null;
    if (view == _View.map) _loadMap();
  });

  @override
  Widget build(BuildContext context) {
    final over = _chat.excludedRegions.length;
    final shorter = _chat.shorterRegions.length;
    final tabs = [
      if (over > 0) (_View.over, '뺀 동 $over곳'),
      if (shorter > 0) (_View.shorter, '통근이 더 짧은 동 $shorter곳'),
      (_View.map, '지도'),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (tabs.length > 1) ...[
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              for (final (view, name) in tabs)
                ChoiceChip(
                  label: Text(name),
                  selected: _view == view,
                  onSelected: (_) => _show(view),
                ),
            ],
          ),
          const SizedBox(height: 10),
        ],
        KoText(_note, style: dialogText),
        if (_view != _View.shorter)
          if (_chat.widerCommute case (final minutes, final count))
            KoText('희망 시간을 $minutes분으로 늘리면 $count곳이 더 나와요.', style: smallMuted),
        const SizedBox(height: 10),
        ...switch (_view) {
          _View.over => _buildOver(),
          _View.shorter => _buildShorter(),
          _View.map => [_buildMap()],
        },
      ],
    );
  }

  String get _note {
    final shown = _chat.visibleRegions;
    if (_view == _View.shorter) {
      double minutes(RecommendedRegion region) =>
          region.detail?.commute.averageMinutes ?? 0;
      final far = shown.reduce((a, b) => minutes(b) > minutes(a) ? b : a);
      return '추천한 ${shown.length}곳 중 통근이 가장 긴 ${far.name}(${minutes(far).round()}분)보다 통근이 짧은 ${_chat.shorterRegions.length}개 동이에요. 예산과 생활까지 함께 보면 종합 점수가 낮아서 ${shown.length}위 안에 들지 못했어요.';
    }
    final count = _chat.excludedRegions.length;
    return count == 0
        ? '살펴본 동이 모두 희망한 $_limit분 안에 들어와요.'
        : '평균 통근시간이 희망한 $_limit분보다 긴 $count개 동이에요. 순위에는 넣지 않았어요.';
  }

  /// 이유는 추천한 마지막 동네와 견주어 가장 크게 밀린 항목이다.
  List<Widget> _buildShorter() => [
    for (final (rank, region) in _chat.shorterRegions) ...[
      ValueRow(
        '${region.district} ${region.name}',
        '평균 ${region.detail!.commute.averageMinutes!.round()}분 · ${_chat.rankText(rank)}',
      ),
      KoText(regionReason(_chat, region), style: smallMuted),
      if (region.detail case RegionDetail(
        depositWon: final deposit?,
        rentWon: final rent?,
      ))
        KoText(
          '보증금 ${formatManwon(deposit)} · 월세 ${formatManwon(rent)}',
          style: smallMuted,
        ),
      const Divider(height: 14),
    ],
  ];

  List<Widget> _buildOver() {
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
          _chat.resultInScope,
          _chat.visibleRegions,
          _limit,
        ),
      );
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const KoText(
            '동을 누르면 순위와 이유가 지도 아래에 나와요. 끌어서 옮기고, 휠이나 + 버튼으로 키워요.',
            style: smallMuted,
          ),
          const SizedBox(height: 8),
          SizedBox(
            height: MediaQuery.sizeOf(context).width < Breakpoints.mobile
                ? 340
                : 500,
            child: SeoulMapView(
              content: content,
              camera: _camera,
              onDong: (index) => setState(() => _picked = index),
              label: '통근시간으로 색칠한 서울 지도. 화살표로 옮기고 더하기, 빼기로 크기를 바꿔요. 통근시간과 이유는 목록에도 있어요.',
            ),
          ),
          const SizedBox(height: 10),
          if (_picked case final index?) ...[
            _buildReason(map.dongs[index]),
            const SizedBox(height: 10),
          ],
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

  Widget _buildReason(MapDong dong) {
    final result = _chat.resultInScope;
    final region = [
      ...result.ranked,
      ...result.excluded,
      ...result.unverified,
    ].where((r) => r.district == dong.district && r.name == dong.name);
    return region.isEmpty
        ? KoText('출근하는 곳이 있는 동이에요. 이번 예시에는 이 동의 값이 없어요.', style: dialogText)
        : RegionReason(chat: _chat, region: region.first);
  }
}
