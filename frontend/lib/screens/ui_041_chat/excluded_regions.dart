import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/map_look.dart';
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

/// 목업 v8.40에 맞춘 '뺀 동 보기' 창(번호 10~18). 회원만 연다(결정 13번).
/// 폭 최대 1140 · 높이 최대 800으로 고정해 탭을 바꿔도 창 크기가 흔들리지 않는다.
Future<void> showExcludedRegions(
  BuildContext context,
  RecommendChatController chat,
) => showDialog<void>(
  context: context,
  barrierColor: AppColors.dialogBarrier,
  builder: (context) => _ExcludedRegionsDialog(chat: chat),
);

enum _View {
  /// 희망 통근을 넘어 뺀 동.
  over,

  /// 통근은 더 짧은데 순위가 낮은 동.
  shorter,
  map,
}

class _ExcludedRegionsDialog extends StatelessWidget {
  const _ExcludedRegionsDialog({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final screen = MediaQuery.sizeOf(context);
    final isMobile = screen.width < Breakpoints.mobile;
    final height = isMobile
        ? screen.height * 0.89
        : math.min(800.0, screen.height * 0.90);
    final title = chat.excludedRegions.isEmpty && chat.shorterRegions.isEmpty
        ? '통근시간 지도'
        : '다른 동네는 왜 빠졌나요?';

    return Dialog(
      insetPadding: EdgeInsets.symmetric(
        horizontal: isMobile ? 10 : 18,
        vertical: isMobile ? 14 : 20,
      ),
      clipBehavior: Clip.antiAlias,
      child: SizedBox(
        width: 1140,
        height: height,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: EdgeInsets.fromLTRB(isMobile ? 16 : 24, 12, 10, 10),
              child: Row(
                children: [
                  Expanded(
                    child: Semantics(
                      header: true,
                      child: KoText(
                        title,
                        style: const TextStyle(
                          fontSize: 20,
                          fontWeight: FontWeight.w800,
                          color: AppColors.ink,
                        ),
                      ),
                    ),
                  ),
                  const DialogCloseButton(),
                ],
              ),
            ),
            const Divider(height: 1),
            Expanded(child: ExcludedRegions(chat: chat)),
          ],
        ),
      ),
    );
  }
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
    _loadMap();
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

  void _editCommute(BuildContext context) {
    Navigator.pop(context);
    _chat.startEditing();
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final over = _chat.excludedRegions.length;
    final shorter = _chat.shorterRegions.length;
    final tabs = [
      if (over > 0) (_View.over, '뺀 동 $over곳'),
      if (shorter > 0) (_View.shorter, '통근이 더 짧은 동 $shorter곳'),
      (_View.map, '지도'),
    ];

    final tabStrip = tabs.length > 1
        ? _StripTabs(tabs: tabs, current: _view, onSelect: _show)
        : null;

    if (isMobile) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (tabStrip != null) ...[tabStrip, const SizedBox(height: 10)],
            Expanded(
              child: _view == _View.map
                  ? SingleChildScrollView(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          KoText(_note, style: smallMuted),
                          if (_widerBox() case final box?) ...[
                            const SizedBox(height: 8),
                            box,
                          ],
                          const SizedBox(height: 10),
                          _buildMapPane(isMobile: true),
                        ],
                      ),
                    )
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        KoText(_note, style: smallMuted),
                        if (_widerBox() case final box?) ...[
                          const SizedBox(height: 8),
                          box,
                        ],
                        const SizedBox(height: 8),
                        Expanded(
                          child: _view == _View.over
                              ? _buildOverScroll(columns: 1)
                              : _buildShorterScroll(columns: 1),
                        ),
                      ],
                    ),
            ),
            const SizedBox(height: 10),
            _ActionFooter(onEditCommute: () => _editCommute(context)),
          ],
        ),
      );
    }

    return Padding(
      padding: const EdgeInsets.fromLTRB(24, 18, 24, 20),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (tabStrip != null) ...[tabStrip, const SizedBox(height: 14)],
                Expanded(
                  child: switch (_view) {
                    _View.over => _buildOverScroll(columns: 2),
                    _View.shorter => _buildShorterScroll(columns: 2),
                    _View.map => _buildMapPane(isMobile: false),
                  },
                ),
              ],
            ),
          ),
          const SizedBox(width: 22),
          SizedBox(
            width: 264,
            child: _RightDescriptionColumn(
              note: _note,
              widerBox: _widerBox(),
              isMapView: _view == _View.map,
              mapFuture: _map,
              chat: _chat,
              limit: _limit,
              pickedIndex: _picked,
              buildReason: _buildReason,
              onEditCommute: () => _editCommute(context),
            ),
          ),
        ],
      ),
    );
  }

  Widget? _widerBox() {
    if (_view == _View.shorter) return null;
    final wider = _chat.widerCommute;
    if (wider == null) return null;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: AppColors.soft,
        border: Border.all(color: AppColors.buttonBorder),
        borderRadius: BorderRadius.circular(4),
      ),
      child: KoText(
        '희망 시간을 ${wider.$1}분으로 늘리면 ${wider.$2}곳이 더 들어와요.',
        style: const TextStyle(
          fontSize: 13.5,
          height: 1.45,
          fontWeight: FontWeight.w700,
          color: AppColors.deepGreen,
        ),
      ),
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

  Widget _buildOverScroll({required int columns}) {
    final near = <RecommendedRegion>[];
    final far = <RecommendedRegion>[];
    for (final region in _chat.excludedRegions) {
      final minutes = region.detail?.commute.averageMinutes;
      if (minutes == null) continue;
      (minutes <= _limit + mapStepMinutes ? near : far).add(region);
    }
    final groups = <(String, Color, List<RecommendedRegion>)>[
      if (near.isNotEmpty)
        (
          '$mapStepMinutes분까지 더 걸림 ${near.length}곳',
          MapLook.of(MapKind.overNear),
          near,
        ),
      if (far.isNotEmpty)
        (
          '$mapStepMinutes분 넘게 더 걸림 ${far.length}곳',
          MapLook.of(MapKind.overFar),
          far,
        ),
    ];
    return CustomScrollView(
      slivers: [
        for (final (title, swatch, regions) in groups) ...[
          SliverPersistentHeader(
            pinned: true,
            delegate: _StickyGroupHeader(title: title, swatch: swatch),
          ),
          SliverList.list(
            children: _inColumns(columns, [
              for (final region in regions)
                _ExcludedDongRow(
                  dong: region.name,
                  district: region.district,
                  trailing:
                      '평균 ${region.detail!.commute.averageMinutes!.round()}분 · ${(region.detail!.commute.averageMinutes! - _limit).ceil()}분 길어요',
                ),
            ]),
          ),
        ],
      ],
    );
  }

  Widget _buildShorterScroll({required int columns}) => ListView(
    children: _inColumns(columns, [
      for (final (rank, region) in _chat.shorterRegions)
        _ExcludedDongRow(
          dong: region.name,
          district: region.district,
          trailing:
              '평균 ${region.detail!.commute.averageMinutes!.round()}분 · ${_chat.rankText(rank)}',
          subtitle: [
            regionReason(_chat, region),
            if (region.detail case RegionDetail(
              depositWon: final deposit?,
              rentWon: final rent?,
            ))
              '보증금 ${formatManwon(deposit)} · 월세 ${formatManwon(rent)}',
          ].join('\n'),
        ),
    ]),
  );

  List<Widget> _inColumns(int columns, List<Widget> items) {
    if (columns <= 1) return items;
    final rows = <Widget>[];
    for (var i = 0; i < items.length; i += 2) {
      rows.add(
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(child: items[i]),
            const SizedBox(width: 18),
            Expanded(
              child: i + 1 < items.length ? items[i + 1] : const SizedBox(),
            ),
          ],
        ),
      );
    }
    return rows;
  }

  Widget _buildMapPane({required bool isMobile}) => FutureBuilder(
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
          height: 320,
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
      final mapWidget = SeoulMapView(
        content: content,
        camera: _camera,
        onDong: (index) => setState(() => _picked = index),
        label:
            '통근시간으로 색칠한 서울 지도. 화살표로 옮기고 더하기, 빼기로 크기를 바꿔요. 통근시간과 이유는 목록에도 있어요.',
      );

      if (!isMobile) return mapWidget;

      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(height: 300, child: mapWidget),
          const SizedBox(height: 10),
          if (_picked case final index?) ...[
            _buildReason(map.dongs[index]),
            const SizedBox(height: 10),
          ],
          MapLegend(
            content: content,
            limit: _limit,
            showsCount: true,
            vertical: true,
            showsMissingDong: true,
          ),
          const SizedBox(height: 6),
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

/// 칸을 셋으로 나눈 띠 모양 탭(번호 12). 휴대폰에서도 한 줄로 유지된다.
class _StripTabs extends StatelessWidget {
  const _StripTabs({
    required this.tabs,
    required this.current,
    required this.onSelect,
  });

  final List<(_View, String)> tabs;
  final _View current;
  final ValueChanged<_View> onSelect;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: AppColors.paper,
        border: Border.all(color: AppColors.buttonBorder),
        borderRadius: BorderRadius.circular(4),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(3),
        child: SizedBox(
          height: 42,
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final (index, (view, label)) in tabs.indexed) ...[
                if (index > 0)
                  const VerticalDivider(
                    width: 1,
                    color: AppColors.buttonBorder,
                  ),
                Expanded(
                  child: Semantics(
                    button: true,
                    selected: view == current,
                    child: Material(
                      color: view == current ? AppColors.soft : AppColors.paper,
                      child: InkWell(
                        onTap: () => onSelect(view),
                        child: Center(
                          child: Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 4),
                            child: FittedBox(
                              fit: BoxFit.scaleDown,
                              child: Text(
                                label,
                                maxLines: 1,
                                style: TextStyle(
                                  fontSize: isMobile ? 12.5 : 14,
                                  fontWeight: view == current
                                      ? FontWeight.w800
                                      : FontWeight.w600,
                                  color: view == current
                                      ? AppColors.deepGreen
                                      : AppColors.ink,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _StickyGroupHeader extends SliverPersistentHeaderDelegate {
  const _StickyGroupHeader({required this.title, required this.swatch});
  final String title;
  final Color swatch;

  @override
  double get minExtent => 38;

  @override
  double get maxExtent => 38;

  @override
  Widget build(
    BuildContext context,
    double shrinkOffset,
    bool overlapsContent,
  ) => ColoredBox(
    color: AppColors.paper,
    child: Align(
      alignment: Alignment.centerLeft,
      child: Row(
        children: [
          Container(
            width: 13,
            height: 13,
            decoration: BoxDecoration(
              color: swatch,
              borderRadius: BorderRadius.circular(3),
              border: Border.all(color: MapLook.border),
            ),
          ),
          const SizedBox(width: 8),
          Text(
            title,
            style: const TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w800,
              color: AppColors.ink,
            ),
          ),
        ],
      ),
    ),
  );

  @override
  bool shouldRebuild(covariant _StickyGroupHeader old) =>
      old.title != title || old.swatch != swatch;
}

/// 동 이름이 진하고 구 이름이 옅으며 아래에 가는 선이 있는 한 줄(번호 13).
class _ExcludedDongRow extends StatelessWidget {
  const _ExcludedDongRow({
    required this.dong,
    required this.district,
    required this.trailing,
    this.subtitle,
  });

  final String dong;
  final String district;
  final String trailing;
  final String? subtitle;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: const BoxDecoration(
      border: Border(bottom: BorderSide(color: AppColors.line)),
    ),
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: 9),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text.rich(
                  TextSpan(
                    children: [
                      TextSpan(
                        text: dong,
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w800,
                          color: AppColors.ink,
                        ),
                      ),
                      TextSpan(
                        text: '  $district',
                        style: const TextStyle(
                          fontSize: 13,
                          color: AppColors.muted,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(width: 8),
              KoText(
                trailing,
                style: const TextStyle(
                  fontSize: 13.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.text,
                ),
              ),
            ],
          ),
          if (subtitle != null) ...[
            const SizedBox(height: 3),
            KoText(subtitle!, style: smallMuted),
          ],
        ],
      ),
    ),
  );
}

/// 오른쪽 264px 설명 칸(번호 11, 15, 16, 17).
class _RightDescriptionColumn extends StatelessWidget {
  const _RightDescriptionColumn({
    required this.note,
    required this.widerBox,
    required this.isMapView,
    required this.mapFuture,
    required this.chat,
    required this.limit,
    required this.pickedIndex,
    required this.buildReason,
    required this.onEditCommute,
  });

  final String note;
  final Widget? widerBox;
  final bool isMapView;
  final Future<(SeoulMap, MapSpot)>? mapFuture;
  final RecommendChatController chat;
  final int limit;
  final int? pickedIndex;
  final Widget Function(MapDong dong) buildReason;
  final VoidCallback onEditCommute;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Expanded(
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              KoText(note, style: const TextStyle(fontSize: 14, height: 1.55)),
              if (widerBox != null) ...[const SizedBox(height: 12), widerBox!],
              if (isMapView) ...[
                const SizedBox(height: 14),
                const Divider(),
                const SizedBox(height: 12),
                FutureBuilder(
                  future: mapFuture,
                  builder: (context, snapshot) {
                    final data = snapshot.data;
                    if (data == null) return const SizedBox.shrink();
                    final (map, goal) = data;
                    final content = MapContent(
                      map: map,
                      goal: goal,
                      entries: mapEntriesOf(
                        map,
                        chat.resultInScope,
                        chat.visibleRegions,
                        limit,
                      ),
                    );
                    return Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (pickedIndex case final index?) ...[
                          buildReason(map.dongs[index]),
                          const SizedBox(height: 14),
                        ] else ...[
                          const KoText(
                            '지도에서 동을 누르면 순위와 이유가 여기에 나와요.',
                            style: smallMuted,
                          ),
                          const SizedBox(height: 12),
                        ],
                        MapLegend(
                          content: content,
                          limit: limit,
                          showsCount: true,
                          vertical: true,
                          showsMissingDong: true,
                        ),
                        const SizedBox(height: 10),
                        const KoText(
                          '동 경계: 통계청 SGIS, 2025년 6월.\n강·공원: © OpenStreetMap 기여자.',
                          style: TextStyle(
                            fontSize: 11.5,
                            height: 1.45,
                            color: AppColors.muted,
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ],
            ],
          ),
        ),
      ),
      const SizedBox(height: 12),
      const Divider(),
      const SizedBox(height: 12),
      _ActionFooter(onEditCommute: onEditCommute),
    ],
  );
}

class _ActionFooter extends StatelessWidget {
  const _ActionFooter({required this.onEditCommute});
  final VoidCallback onEditCommute;

  @override
  Widget build(BuildContext context) => Row(
    children: [
      OutlinedButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('닫기'),
      ),
      const SizedBox(width: 8),
      Expanded(
        child: FilledButton(
          onPressed: onEditCommute,
          style: FilledButton.styleFrom(
            padding: const EdgeInsets.symmetric(horizontal: 10),
          ),
          child: const FittedBox(
            fit: BoxFit.scaleDown,
            child: Text('희망 시간 바꾸기'),
          ),
        ),
      ),
    ],
  );
}
