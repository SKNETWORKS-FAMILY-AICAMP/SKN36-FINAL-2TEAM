import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/more_section.dart';

/// 보증금과 월세가 어느 금액대에 많은지. 전세는 따로 펼쳐 본다.
class PriceSection extends StatelessWidget {
  const PriceSection({super.key, required this.region});
  final RecommendedRegion region;

  @override
  Widget build(BuildContext context) {
    final detail = region.detail!;
    final valueName = detail.isFictional ? '예시 대표값' : '가운데 값';
    final cards = [
      _PriceCard(
        key: ValueKey('deposit-${region.itemId}'),
        title: '${region.name}의 보증금은 어떤가요?',
        value: detail.depositWon,
        unit: valueName,
        axis: '보증금',
        bins: detail.depositBins,
        scale: _scale(detail.depositBins),
        detail: detail,
      ),
      _PriceCard(
        key: ValueKey('rent-${region.itemId}'),
        title: '${region.name}의 월세는 어떤가요?',
        value: detail.rentWon,
        unit: '$valueName / 월',
        axis: '한 달 월세',
        bins: detail.rentBins,
        scale: _scale(detail.rentBins),
        detail: detail,
      ),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (MediaQuery.sizeOf(context).width >= Breakpoints.compactHeader)
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(child: cards[0]),
              const SizedBox(width: 32),
              Expanded(child: cards[1]),
            ],
          )
        else ...[
          cards[0],
          const SizedBox(height: 26),
          cards[1],
        ],
        const SizedBox(height: 10),
        MoreSection(
          title: '전세 금액 분포 보기',
          children: [
            KoText(
              [
                detail.isFictional
                    ? '신규 전세 계약의 가상 자료예요.'
                    : '신규 전세 ${detail.leaseLocalTrades}건 · 2025년 11월~2026년 10월.',
                '전세 보증금 그대로이며 월세로 바꾸어 계산하지 않아요.',
                if (detail.isFictional)
                  '\n동 안의 전세 거래가 ${detail.leaseLocalTrades}건이라 주변 동네까지 넓혀 본 값이에요.'
                else if (detail.leaseLocalTrades < 30)
                  '\n거래가 적어서 참고로만 봐 주세요.',
              ].join(' ').replaceAll(' \n', '\n'),
              style: smallMuted,
            ),
            const SizedBox(height: 8),
            for (final bin in detail.leaseBins)
              ValueRow('${bin.label}만 원', '${bin.count}건'),
          ],
        ),
      ],
    );
  }

  /// 거래 수가 동마다 크게 달라서(수십 건~수백 건) 눈금을 동마다 맞춘다.
  int _scale(List<PriceBin> bins) =>
      [1, for (final bin in bins) bin.count].reduce(math.max);
}

class _PriceCard extends StatefulWidget {
  const _PriceCard({
    super.key,
    required this.title,
    required this.value,
    required this.unit,
    required this.axis,
    required this.bins,
    required this.scale,
    required this.detail,
  });
  final String title;
  final int? value;
  final String unit;
  final String axis;
  final List<PriceBin> bins;
  final int scale;
  final RegionDetail detail;

  @override
  State<_PriceCard> createState() => _PriceCardState();
}

class _PriceCardState extends State<_PriceCard> {
  /// 처음에는 거래가 가장 많은 구간을 고른다.
  late int _selected = widget.bins.isEmpty
      ? 0
      : widget.bins.indexed
            .reduce((a, b) => b.$2.count > a.$2.count ? b : a)
            .$1;

  @override
  Widget build(BuildContext context) {
    final detail = widget.detail;
    final total = widget.bins.fold(0, (sum, bin) => sum + bin.count);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        CardLabel('주거비 · 신규 월세 계약의 ${detail.isFictional ? '가상' : '실제'} 분포'),
        const SizedBox(height: 4),
        CardTitle(widget.title),
        const SizedBox(height: 8),
        Text.rich(
          TextSpan(
            text: formatManwon(widget.value),
            style: const TextStyle(
              fontSize: 27,
              fontWeight: FontWeight.w800,
              color: AppColors.ink,
            ),
            children: [TextSpan(text: ' ${widget.unit}', style: smallMuted)],
          ),
        ),
        const SizedBox(height: 12),
        if (widget.bins.isEmpty)
          const KoText('거래가 적어서 분포를 보여 드리지 않아요.', style: smallMuted)
        else ...[
          SizedBox(
            height: 196,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                for (final (index, bin) in widget.bins.indexed)
                  Expanded(child: _bar(index, bin)),
              ],
            ),
          ),
          const SizedBox(height: 8),
          KoText(
            '가로: ${widget.axis}(만 원) · 세로: 거래 수(건)\n거래 수가 동마다 달라서 세로 눈금도 동마다 달라요.',
            style: smallMuted,
          ),
          const SizedBox(height: 10),
          Semantics(
            liveRegion: true,
            child: Container(
              padding: const EdgeInsets.all(11),
              decoration: BoxDecoration(
                color: AppColors.notice,
                borderRadius: BorderRadius.circular(8),
              ),
              child: KoText(
                '${widget.bins[_selected].label}만 원 구간 · ${widget.bins[_selected].count}건 / 전체 $total건',
                style: const TextStyle(
                  fontSize: 13.5,
                  color: AppColors.deepGreen,
                ),
              ),
            ),
          ),
        ],
        const SizedBox(height: 10),
        KoText(
          '${detail.isFictional ? '예시 기간 2026년 7~12월' : '2025년 11월~2026년 10월'} · 신규 월세 계약 $total건\n전세 금액을 월세로 바꾼 자료가 아니에요.',
          style: smallMuted,
        ),
        if (detail.isWidened)
          KoText(
            '주변 동네까지 넓혀 본 값 · 동 안 ${detail.localTrades}건 → 주변 포함 ${detail.wideTrades}건',
            style: warningText,
          ),
      ],
    );
  }

  Widget _bar(int index, PriceBin bin) {
    final isOn = index == _selected;
    return Semantics(
      button: true,
      selected: isOn,
      label: '${bin.label}만 원 구간 ${bin.count}건',
      excludeSemantics: true,
      child: InkWell(
        onTap: () => setState(() => _selected = index),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.end,
          children: [
            Text(
              '${bin.count}건',
              style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 4),
            Container(
              height: 132 * bin.count / widget.scale,
              margin: const EdgeInsets.symmetric(horizontal: 9),
              decoration: BoxDecoration(
                color: isOn ? AppColors.green : AppColors.softBar,
                borderRadius: const BorderRadius.vertical(
                  top: Radius.circular(6),
                ),
              ),
            ),
            const Divider(color: AppColors.rule),
            SizedBox(height: 34, child: _binLabel(bin.label)),
          ],
        ),
      ),
    );
  }

  /// 좁은 칸에서 옆 금액과 붙지 않게 양옆을 띄우고, 모자라면 '~' 뒤에서 줄을 바꾼다.
  Widget _binLabel(String label) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 4),
    child: LayoutBuilder(
      builder: (context, constraints) => FittedBox(
        fit: BoxFit.scaleDown,
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: BoxConstraints(maxWidth: constraints.maxWidth),
          child: Text(
            label.replaceFirst('~', '~\u200B'),
            textAlign: TextAlign.center,
            style: const TextStyle(fontSize: 12, height: 1.35),
          ),
        ),
      ),
    ),
  );
}
