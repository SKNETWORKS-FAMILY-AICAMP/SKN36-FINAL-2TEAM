import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

enum SideRailMascotKind { danji, hanji }

/// 추천 챗봇, 도우미 챗봇, 마이페이지의 넓은 화면 왼쪽 메뉴가 함께 쓰는 크기 계산식.
class SideRailMetrics {
  factory SideRailMetrics.of(Size window, double railHeight) {
    final w = window.width;
    final h = window.height;
    final width = clamp(232, 0.176 * w, 296);
    return SideRailMetrics._(
      windowWidth: w,
      windowHeight: h,
      railHeight: railHeight,
      width: width,
      innerWidth: width - 1 - padLeft - padRight,
      padTop: clamp(18, 0.034 * h, 32),
      titleSize: clamp(27, 14 + 0.023 * h, 38),
      bodySize: clamp(15, 8.7 + 0.0093 * h, 18),
      midSize: clamp(14, 7.5 + 0.0093 * h, 17),
      labelSize: clamp(13, 6.7 + 0.0093 * h, 16),
      smallSize: clamp(12, 6.6 + 0.0078 * h, 14),
      mascotHeight: clamp(96, railHeight - 416, 290),
      ruleGap: clamp(10, 0.02 * h, 20),
    );
  }

  const SideRailMetrics._({
    required this.windowWidth,
    required this.windowHeight,
    required this.railHeight,
    required this.width,
    required this.innerWidth,
    required this.padTop,
    required this.titleSize,
    required this.bodySize,
    required this.midSize,
    required this.labelSize,
    required this.smallSize,
    required this.mascotHeight,
    required this.ruleGap,
  });

  static const padLeft = 30.0;
  static const padRight = 26.0;
  static const padBottom = 16.0;
  static const mascotBottomGap = 12.0;

  final double windowWidth;
  final double windowHeight;
  final double railHeight;

  /// 오른쪽 1px 선을 포함한 칸 전체 너비.
  final double width;

  /// 안쪽 내용 너비(오른쪽 1px 선과 좌우 여백 제외).
  final double innerWidth;
  final double padTop;
  final double titleSize;
  final double bodySize;
  final double midSize;
  final double labelSize;
  final double smallSize;
  final double mascotHeight;
  final double ruleGap;

  static double clamp(double min, double value, double max) =>
      value < min ? min : (value > max ? max : value);
}

TextStyle sideRailTextStyle({
  required double fontSize,
  required double height,
  required Color color,
  FontWeight fontWeight = FontWeight.w400,
  double? letterSpacing,
}) => TextStyle(
  fontFamily: 'Pretendard',
  fontSize: fontSize,
  height: height,
  fontWeight: fontWeight,
  color: color,
  letterSpacing: letterSpacing,
  leadingDistribution: TextLeadingDistribution.even,
);

/// 추천·도우미 챗봇의 왼쪽 메뉴 틀.
/// 창 높이 600 이상에서는 스크롤 없이 캐릭터가 바닥에 고정되고,
/// 창이 아주 낮거나 글자를 크게 키워 자리가 모자라면 캐릭터를 먼저 줄인 뒤 숨기고
/// 그다음에만 위쪽 내용을 막대 없이 굴릴 수 있게 한다.
class ChatSideRail extends StatelessWidget {
  const ChatSideRail({
    super.key,
    required this.title,
    required this.subtitle,
    required this.mascot,
    required this.mascotSemanticLabel,
    required this.bottomLabel,
    required this.onBottomTap,
    required this.bodyBuilder,
  });

  final String title;
  final String subtitle;
  final SideRailMascotKind mascot;
  final String mascotSemanticLabel;
  final String bottomLabel;
  final VoidCallback onBottomTap;
  final Widget Function(BuildContext context, SideRailMetrics metrics)
  bodyBuilder;

  @override
  Widget build(BuildContext context) {
    final window = MediaQuery.sizeOf(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        final railHeight = constraints.maxHeight.isFinite
            ? constraints.maxHeight
            : window.height - 76;
        final m = SideRailMetrics.of(window, railHeight);
        return SideRailContainer(
          metrics: m,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SideRailHeader(
                metrics: m,
                title: title,
                titleColor: AppColors.railTitle,
                subtitle: subtitle,
                showRays: true,
              ),
              const ColoredBox(
                color: AppColors.railRule,
                child: SizedBox(height: 2, width: double.infinity),
              ),
              Expanded(
                child: LayoutBuilder(
                  builder: (context, middleBox) => ScrollConfiguration(
                    behavior: ScrollConfiguration.of(context)
                        .copyWith(scrollbars: false),
                    child: SingleChildScrollView(
                      physics: const ClampingScrollPhysics(),
                      child: _AdaptiveMascotColumn(
                        availableHeight: middleBox.maxHeight,
                        maxMascotHeight: m.mascotHeight,
                        bottomGap: SideRailMetrics.mascotBottomGap,
                        content: bodyBuilder(context, m),
                        mascot: _FlexibleMascotBox(
                          innerWidth: m.innerWidth,
                          kind: mascot,
                          semanticLabel: mascotSemanticLabel,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              SideRailBottomButton(
                metrics: m,
                label: bottomLabel,
                onTap: onBottomTap,
              ),
            ],
          ),
        );
      },
    );
  }
}

/// 세 화면이 함께 쓰는 왼쪽 메뉴 바탕과 오른쪽 1px 선.
class SideRailContainer extends StatelessWidget {
  const SideRailContainer({
    super.key,
    required this.metrics,
    required this.child,
  });

  final SideRailMetrics metrics;
  final Widget child;

  @override
  Widget build(BuildContext context) => Container(
    width: metrics.width,
    decoration: const BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment(-0.88, -1.01),
        end: Alignment(0.88, 1.01),
        stops: [0.0, 0.68, 1.0],
        colors: AppColors.chatBackground,
      ),
      border: Border(right: BorderSide(color: AppColors.railBorder, width: 1)),
    ),
    padding: const EdgeInsets.only(
      left: SideRailMetrics.padLeft,
      right: SideRailMetrics.padRight,
    ),
    child: child,
  );
}

/// 왼쪽 메뉴 상단 제목, 노란 장식, 한 줄 소개(마이페이지는 같은 높이의 빈칸).
class SideRailHeader extends StatelessWidget {
  const SideRailHeader({
    super.key,
    required this.metrics,
    required this.title,
    required this.titleColor,
    required this.showRays,
    this.subtitle,
  });

  final SideRailMetrics metrics;
  final String title;
  final Color titleColor;
  final String? subtitle;
  final bool showRays;

  @override
  Widget build(BuildContext context) {
    final titleBoxHeight = metrics.titleSize * 1.25;
    final introBoxHeight = metrics.midSize * 1.45;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(height: metrics.padTop),
        Stack(
          clipBehavior: Clip.none,
          children: [
            if (showRays)
              const Positioned(
                left: -15,
                top: -15,
                child: ExcludeSemantics(
                  child: CustomPaint(
                    size: Size(25, 23),
                    painter: _YellowRaysPainter(),
                  ),
                ),
              ),
            ConstrainedBox(
              constraints: BoxConstraints(minHeight: titleBoxHeight),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Semantics(
                  header: true,
                  child: Text(
                    title,
                    style: sideRailTextStyle(
                      fontSize: metrics.titleSize,
                      height: 1.25,
                      letterSpacing: -0.9,
                      fontWeight: FontWeight.w800,
                      color: titleColor,
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 5),
        if (subtitle != null)
          ConstrainedBox(
            constraints: BoxConstraints(minHeight: introBoxHeight),
            child: Align(
              alignment: Alignment.centerLeft,
              child: KoText(
                subtitle!,
                style: sideRailTextStyle(
                  fontSize: metrics.midSize,
                  height: 1.45,
                  color: AppColors.muted,
                ),
              ),
            ),
          )
        else
          SizedBox(height: introBoxHeight),
        SizedBox(height: metrics.ruleGap),
      ],
    );
  }
}

/// 바닥 고정 캐릭터와 타원형 바닥 그림자.
class SideRailMascot extends StatelessWidget {
  const SideRailMascot({
    super.key,
    required this.innerWidth,
    required this.boxHeight,
    required this.kind,
    this.semanticLabel,
  });

  final double innerWidth;
  final double boxHeight;
  final SideRailMascotKind kind;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) {
    if (boxHeight <= 0) return const SizedBox.shrink();
    final s = math.min(innerWidth, boxHeight);
    final shadowHeight = math.min(35.0, boxHeight * 0.45);
    return SizedBox(
      width: innerWidth,
      height: boxHeight,
      child: Stack(
        clipBehavior: Clip.none,
        alignment: Alignment.bottomCenter,
        children: [
          Positioned(
            left: -10,
            right: -10,
            bottom: 4,
            height: shadowHeight,
            child: const ExcludeSemantics(
              child: CustomPaint(painter: _GroundShadowPainter()),
            ),
          ),
          Align(
            alignment: Alignment.bottomCenter,
            child: switch (kind) {
              SideRailMascotKind.hanji => Image.asset(
                'assets/images/hanji_checklist.webp',
                width: s,
                height: s,
                fit: BoxFit.contain,
                semanticLabel: semanticLabel,
                excludeFromSemantics: semanticLabel == null,
              ),
              SideRailMascotKind.danji => Image.asset(
                'assets/images/danji_map.webp',
                width: 0.99 * s,
                fit: BoxFit.contain,
                semanticLabel: semanticLabel,
                excludeFromSemantics: semanticLabel == null,
              ),
            },
          ),
        ],
      ),
    );
  }
}

class _FlexibleMascotBox extends StatelessWidget {
  const _FlexibleMascotBox({
    required this.innerWidth,
    required this.kind,
    this.semanticLabel,
  });

  final double innerWidth;
  final SideRailMascotKind kind;
  final String? semanticLabel;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) => SideRailMascot(
      innerWidth: innerWidth,
      boxHeight: box.maxHeight,
      kind: kind,
      semanticLabel: semanticLabel,
    ),
  );
}

/// 왼쪽 메뉴 맨 아래의 다른 챗봇 이동 버튼.
/// 보이는 자리(위 1px 선 + 위 10 + 글자 + 아래 1)는 목업과 맞추고,
/// 누르는 영역은 아래 여백(16)까지 넓혀 높이 40 이상을 보장한다.
class SideRailBottomButton extends StatelessWidget {
  const SideRailBottomButton({
    super.key,
    required this.metrics,
    required this.label,
    required this.onTap,
  });

  final SideRailMetrics metrics;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final textHeight = metrics.bodySize * 1.4;
    return Semantics(
      button: true,
      label: label,
      excludeSemantics: true,
      onTap: onTap,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          onTap: onTap,
          child: Container(
            decoration: const BoxDecoration(
              border: Border(
                top: BorderSide(color: AppColors.railBottomRule, width: 1),
              ),
            ),
            padding: const EdgeInsets.only(
              top: 10,
              bottom: 1 + SideRailMetrics.padBottom,
            ),
            child: ConstrainedBox(
              constraints: BoxConstraints(minHeight: textHeight),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Text(
                    label,
                    style: sideRailTextStyle(
                      fontSize: metrics.bodySize,
                      height: 1.4,
                      fontWeight: FontWeight.w700,
                      color: AppColors.railBottomText,
                    ),
                  ),
                  const CustomPaint(
                    size: Size(18, 18),
                    painter: _RightChevronPainter(AppColors.railBottomText),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _YellowRaysPainter extends CustomPainter {
  const _YellowRaysPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = AppColors.railRay
      ..style = PaintingStyle.fill;
    const shapes = <List<Offset>>[
      [
        Offset(1, 10),
        Offset(3.4, 10),
        Offset(11, 16.3),
        Offset(11, 19),
        Offset(9.2, 19),
        Offset(1, 12.1),
      ],
      [
        Offset(8, 2),
        Offset(11.5, 2),
        Offset(18, 14.2),
        Offset(18, 15),
        Offset(14.5, 15),
        Offset(8, 2.8),
      ],
      [Offset(18.2, 0), Offset(20.2, 0), Offset(22.7, 12), Offset(20.8, 12)],
    ];
    for (final points in shapes) {
      canvas.drawPath(Path()..addPolygon(points, true), paint);
    }
  }

  @override
  bool shouldRepaint(covariant _YellowRaysPainter oldDelegate) => false;
}

class _GroundShadowPainter extends CustomPainter {
  const _GroundShadowPainter();

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    final rx = size.width / 2;
    final ry = size.height / 2;
    canvas
      ..save()
      ..translate(rx, ry)
      ..scale(rx, ry);
    final paint = Paint()
      ..shader = ui.Gradient.radial(Offset.zero, 1.0, [
        AppColors.railShadow,
        AppColors.railShadow.withValues(alpha: 0),
      ]);
    canvas
      ..drawOval(Rect.fromCircle(center: Offset.zero, radius: 1.0), paint)
      ..restore();
  }

  @override
  bool shouldRepaint(covariant _GroundShadowPainter oldDelegate) => false;
}

class _RightChevronPainter extends CustomPainter {
  const _RightChevronPainter(this.color);
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    final scaleX = size.width / 24.0;
    final scaleY = size.height / 24.0;
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.35
      ..strokeCap = StrokeCap.round
      ..strokeJoin = StrokeJoin.round;
    final path = Path()
      ..moveTo(9 * scaleX, 5 * scaleY)
      ..lineTo(16 * scaleX, 12 * scaleY)
      ..lineTo(9 * scaleX, 19 * scaleY);
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(covariant _RightChevronPainter oldDelegate) =>
      oldDelegate.color != color;
}

/// 위쪽 내용 높이를 먼저 재어 남는 자리가 M보다 작으면 캐릭터부터 줄이고(최소 48),
/// 그래도 모자라면 캐릭터를 숨긴 뒤 위쪽 내용이 스크롤되도록 높이를 늘린다.
class _AdaptiveMascotColumn extends MultiChildRenderObjectWidget {
  _AdaptiveMascotColumn({
    required this.availableHeight,
    required this.maxMascotHeight,
    required this.bottomGap,
    required Widget content,
    required Widget mascot,
  }) : super(children: [content, mascot]);

  final double availableHeight;
  final double maxMascotHeight;
  final double bottomGap;

  @override
  RenderObject createRenderObject(BuildContext context) =>
      _RenderAdaptiveMascotColumn(
        availableHeight: availableHeight,
        maxMascotHeight: maxMascotHeight,
        bottomGap: bottomGap,
      );

  @override
  void updateRenderObject(
    BuildContext context,
    _RenderAdaptiveMascotColumn renderObject,
  ) {
    renderObject
      ..availableHeight = availableHeight
      ..maxMascotHeight = maxMascotHeight
      ..bottomGap = bottomGap;
  }
}

class _AdaptiveParentData extends ContainerBoxParentData<RenderBox> {}

class _RenderAdaptiveMascotColumn extends RenderBox
    with
        ContainerRenderObjectMixin<RenderBox, _AdaptiveParentData>,
        RenderBoxContainerDefaultsMixin<RenderBox, _AdaptiveParentData> {
  _RenderAdaptiveMascotColumn({
    required this._availableHeight,
    required this._maxMascotHeight,
    required this._bottomGap,
  });

  static const _minVisibleMascot = 48.0;

  double _availableHeight;
  set availableHeight(double value) {
    if (_availableHeight == value) return;
    _availableHeight = value;
    markNeedsLayout();
  }

  double _maxMascotHeight;
  set maxMascotHeight(double value) {
    if (_maxMascotHeight == value) return;
    _maxMascotHeight = value;
    markNeedsLayout();
  }

  double _bottomGap;
  set bottomGap(double value) {
    if (_bottomGap == value) return;
    _bottomGap = value;
    markNeedsLayout();
  }

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! _AdaptiveParentData) {
      child.parentData = _AdaptiveParentData();
    }
  }

  @override
  void performLayout() {
    final width = constraints.maxWidth;
    final content = firstChild!;
    final mascot = lastChild!;

    content.layout(BoxConstraints(maxWidth: width), parentUsesSize: true);
    (content.parentData! as _AdaptiveParentData).offset = Offset.zero;

    final remaining = _availableHeight - content.size.height - _bottomGap;
    final double mascotH;
    if (remaining >= _maxMascotHeight) {
      mascotH = _maxMascotHeight;
    } else if (remaining >= _minVisibleMascot) {
      mascotH = remaining;
    } else {
      mascotH = 0;
    }

    mascot.layout(
      BoxConstraints.tight(Size(width, mascotH)),
      parentUsesSize: true,
    );
    final totalHeight = mascotH > 0
        ? _availableHeight
        : math.max(_availableHeight, content.size.height + _bottomGap);
    (mascot.parentData! as _AdaptiveParentData).offset = Offset(
      0,
      totalHeight - _bottomGap - mascotH,
    );
    size = constraints.constrain(Size(width, totalHeight));
  }

  @override
  void paint(PaintingContext context, Offset offset) =>
      defaultPaint(context, offset);

  @override
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) =>
      defaultHitTestChildren(result, position: position);
}
