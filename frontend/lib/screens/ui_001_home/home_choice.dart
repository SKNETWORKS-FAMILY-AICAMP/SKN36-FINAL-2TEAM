import 'dart:math';

import 'package:material_ui/material_ui.dart';

import '../../app/landing_look.dart';
import '../../app/theme.dart';
import '../../platform/landing_motion.dart';
import '../../widgets/ko_text.dart';
import 'landing_marks.dart';

/// 랜딩 아래 화면: 두 챗봇을 나란히 두고 고르게 한다(하단 A안, 12-24 확정).
class HomeChoices extends StatelessWidget {
  const HomeChoices({
    super.key,
    required this.look,
    required this.height,
    required this.isMoving,
    required this.onFind,
    required this.onFindExample,
    required this.onHelp,
  });

  final LandingLook look;

  /// 한 화면의 높이. 넓은 화면에서는 두 칸이 이 높이를 채운다.
  final double height;

  /// 지금 눈을 움직일지. 화면 밖에 있으면 false다.
  final bool isMoving;
  final VoidCallback onFind;
  final VoidCallback onFindExample;
  final VoidCallback onHelp;

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.sizeOf(context).width;
    final isMobile = width < Breakpoints.mobile;
    final cardHeight = isMobile
        ? (height * 0.74).clamp(440.0, 520.0)
        : max(height - 50, 500.0);
    final find = _Choice(
      look: look,
      height: cardHeight,
      isMoving: isMoving,
      sky: look.findSky,
      scene: look.find,
      sceneLabel: '지도를 펼쳐 든 단지',
      edge: look.findEdge,
      top: look.findTop,
      name: '추천 챗봇',
      title: '어디에 살면 좋을지\n찾고 있다면',
      lead: '예산과 통근시간을 말하면\n서울 동네 3곳을 골라 드려요.',
      buttonLabel: '나에게 맞는 동네 찾기',
      isPrimary: true,
      onPressed: onFind,
      example: '강남역으로 출근해요',
      onExample: onFindExample,
    );
    final help = _Choice(
      look: look,
      height: cardHeight,
      isMoving: isMoving,
      sky: look.helpSky,
      scene: look.help,
      sceneLabel: '체크리스트를 든 한지',
      edge: look.helpEdge,
      top: look.helpTop,
      isRight: true,
      name: '도우미 챗봇',
      title: '계약과 지원 정책이\n궁금하다면',
      lead: '계약서 확인부터 신청 서류까지\n하나씩 같이 살펴봐요.',
      buttonLabel: '계약·정책 도움받기',
      onPressed: onHelp,
      example: '지원 정책이 궁금해요',
      onExample: onHelp,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (isMobile) ...[
          find,
          help,
        ] else
          Row(
            children: [
              Expanded(child: find),
              Expanded(child: help),
            ],
          ),
        Container(
          color: look.noteBackground,
          padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
          child: KoText(
            '로그인 없이 시작할 수 있어요. 서울 지역만 추천해요.',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 15, height: 1.45, color: look.noteText),
          ),
        ),
      ],
    );
  }
}

class _Choice extends StatelessWidget {
  const _Choice({
    required this.look,
    required this.height,
    required this.isMoving,
    required this.sky,
    required this.scene,
    required this.sceneLabel,
    required this.name,
    required this.title,
    required this.lead,
    required this.buttonLabel,
    required this.onPressed,
    required this.example,
    required this.onExample,
    required this.edge,
    required this.top,
    this.isRight = false,
    this.isPrimary = false,
  });

  final LandingLook look;
  final double height;
  final bool isMoving;
  final Color sky;
  final String scene;
  final String sceneLabel;

  /// 그림 바깥쪽에 옆으로 늘여 붙일 하늘과 땅.
  final String edge;

  /// 그림 위로 늘여 붙일 하늘과 초롱 줄.
  final String top;

  /// 넓은 화면에서 오른쪽에 놓이는 칸인지.
  final bool isRight;
  final String name;
  final String title;
  final String lead;
  final String buttonLabel;
  final VoidCallback onPressed;
  final String example;
  final VoidCallback onExample;
  final bool isPrimary;

  static const _sceneSize = Size(2096, 1924);

  /// 글 묶음 폭(755px) 안에서 캐릭터와 달이 버튼에 닿지 않는 가장 큰 배율.
  static const _maxScale = (755 - 268) / 668;

  @override
  Widget build(BuildContext context) {
    final screen = MediaQuery.sizeOf(context).width;
    final isMobile = screen < Breakpoints.mobile;
    final isNarrow = screen <= 1100;
    return SizedBox(
      height: height,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final width = constraints.maxWidth;
          final margin = isMobile
              ? 22.0
              : isNarrow
              ? 36.0
              : max(56.0, (screen - 1510) / 2);
          // 넓은 화면에서는 두 칸이 가운데 선을 기준으로 대칭이 되게,
          // 오른쪽 칸의 글은 가운데 선 옆에 두고 그림은 바깥 여백만큼 들인다.
          final left = isRight && !isNarrow ? 64.0 : margin;
          final shift = isRight ? max(0.0, margin - 56) : 0.0;
          // 캐릭터가 글을 가리지 않는 크기로 줄인다. 좁은 화면은 그림으로 칸을 채우고,
          // 넓은 화면은 그림을 더 키우지 않고 남는 곳에 하늘과 땅을 이어 붙인다.
          final fit = isMobile
              ? (height - 285) / 710
              : (width - margin - 268) / 668;
          final scale = max(
            min(height / 1024, fit),
            isNarrow
                ? max(height / _sceneSize.height, width / _sceneSize.width)
                : min(height / _sceneSize.height, _maxScale),
          );
          final scene = _sceneSize * scale;
          final sideGap = isRight ? shift : width - scene.width;
          return ClipRect(
            child: ColoredBox(
              color: sky,
              child: Stack(
                children: [
                  // 이음새가 비치지 않게 그림 밑으로 4px씩 겹친다.
                  if (sideGap > 0)
                    Positioned(
                      left: isRight ? null : 0,
                      right: isRight ? 0 : null,
                      bottom: 0,
                      width: sideGap + 4,
                      height: scene.height,
                      child: _stretched(edge),
                    ),
                  if (height > scene.height)
                    Positioned(
                      right: shift,
                      top: 0,
                      width: scene.width,
                      height: height - scene.height + 4,
                      child: _stretched(top),
                    ),
                  Positioned(
                    right: shift,
                    bottom: 0,
                    width: scene.width,
                    height: scene.height,
                    child: Image.asset(
                      this.scene,
                      fit: BoxFit.fill,
                      semanticLabel: sceneLabel,
                    ),
                  ),
                  Positioned.fill(
                    child: Snowfall(
                      isRunning: isMoving,
                      count: isMobile ? 24 : 40,
                      color: look.snow,
                    ),
                  ),
                  Positioned(
                    left: left,
                    top: isMobile ? 36 : 0,
                    bottom: isMobile ? null : height * 0.09,
                    right: 16,
                    child: Align(
                      alignment: isNarrow
                          ? const Alignment(-1, -0.7)
                          : Alignment.centerLeft,
                      heightFactor: isMobile ? 1 : null,
                      child: _copy(screen, isMobile),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }

  Widget _stretched(String image) =>
      Image.asset(image, fit: BoxFit.fill, excludeFromSemantics: true);

  Widget _copy(double screen, bool isMobile) {
    final titleSize = isMobile ? 27.0 : (screen * 0.0275).clamp(26.0, 44.0);
    final button = ButtonStyle(
      minimumSize: WidgetStatePropertyAll(Size(48, isMobile ? 50 : 56)),
      padding: WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: isMobile ? 20 : 26),
      ),
      textStyle: WidgetStatePropertyAll(
        TextStyle(
          fontFamily: 'Pretendard',
          fontSize: isMobile ? 17 : 19,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
    const arrow = Icon(Icons.chevron_right, size: 24);
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          name,
          style: TextStyle(
            fontSize: isMobile ? 16 : 18,
            fontWeight: FontWeight.w800,
            color: look.kicker,
          ),
        ),
        SizedBox(height: isMobile ? 8 : 12),
        Semantics(
          header: true,
          child: KoText(
            title,
            style: TextStyle(
              fontSize: titleSize,
              height: 1.28,
              letterSpacing: titleSize * -0.035,
              fontWeight: FontWeight.w800,
              color: look.title,
            ),
          ),
        ),
        SizedBox(height: isMobile ? 10 : 16),
        KoText(
          lead,
          style: TextStyle(
            fontSize: isMobile ? 15 : (screen * 0.0125).clamp(15.0, 20.0),
            height: 1.6,
            color: look.body,
          ),
        ),
        SizedBox(height: isMobile ? 18 : 28),
        if (isPrimary)
          FilledButton.icon(
            onPressed: onPressed,
            iconAlignment: IconAlignment.end,
            icon: arrow,
            label: Text(buttonLabel),
            style: button,
          )
        else
          OutlinedButton.icon(
            onPressed: onPressed,
            iconAlignment: IconAlignment.end,
            icon: arrow,
            label: Text(buttonLabel),
            style: button.merge(landingOutlined(look)),
          ),
        const SizedBox(height: 10),
        TextButton.icon(
          onPressed: onExample,
          icon: const Icon(Icons.chat_outlined, size: 19),
          label: Text(example),
          style: TextButton.styleFrom(
            foregroundColor: look.link,
            padding: EdgeInsets.zero,
            minimumSize: const Size(44, 44),
            textStyle: TextStyle(
              fontFamily: 'Pretendard',
              fontSize: isMobile ? 14 : 16,
              decoration: TextDecoration.underline,
              decorationColor: look.buttonLine,
            ),
          ),
        ),
      ],
    );
  }
}
