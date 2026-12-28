import 'dart:math';

import 'package:material_ui/material_ui.dart';
import 'package:video_player/video_player.dart';

import '../../app/landing_look.dart';
import '../../app/theme.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';
import 'landing_film.dart';
import 'landing_marks.dart';
import 'landing_motion.dart';

/// 랜딩 위 화면: 집 앞에서 인사하는 단지와 한지, 서비스 한 줄 소개.
class HomeHero extends StatefulWidget {
  const HomeHero({
    super.key,
    required this.look,
    required this.height,
    required this.isMoving,
    required this.isPaused,
    required this.onPause,
    required this.onStart,
  });

  final LandingLook look;
  final double height;

  /// 지금 영상과 눈을 움직일지. 화면 밖에 있으면 false다.
  final bool isMoving;

  /// 사용자가 멈춤 버튼을 눌렀는지.
  final bool isPaused;
  final VoidCallback onPause;
  final VoidCallback onStart;

  @override
  State<HomeHero> createState() => _HomeHeroState();
}

class _HomeHeroState extends State<HomeHero> {
  final _film = LandingFilm();

  @override
  void initState() {
    super.initState();
    _film.update(look: widget.look, isRunning: widget.isMoving);
  }

  @override
  void didUpdateWidget(HomeHero oldWidget) {
    super.didUpdateWidget(oldWidget);
    _film.update(look: widget.look, isRunning: widget.isMoving);
  }

  @override
  void dispose() {
    _film.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final look = widget.look;
    final height = widget.height;
    final width = MediaQuery.sizeOf(context).width;
    final isMobile = width < Breakpoints.mobile;
    // 글이 그림 위에 겹치지 않게, 좁으면 그림을 아래쪽에만 둔다.
    final pictureHeight = isMobile
        ? height * 0.62
        : width <= 1100
        ? min(height, width * 0.5625)
        : height;
    final area = Rect.fromLTWH(0, height - pictureHeight, width, pictureHeight);
    final frame = _cover(
      area,
      isMobile ? const Alignment(0.86, 1) : const Alignment(1, 0.76),
    );
    final sky = BoxDecoration(
      gradient: LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: look.sky,
      ),
    );
    return SizedBox(
      height: height,
      child: DecoratedBox(
        decoration: sky,
        child: ListenableBuilder(
          listenable: _film,
          builder: (context, _) => Stack(
            clipBehavior: Clip.hardEdge,
            children: [
              Positioned.fromRect(
                rect: area,
                child: ClipRect(
                  child: Stack(
                    children: [
                      Positioned.fromRect(
                        rect: frame.shift(-area.topLeft),
                        child: _Picture(look: look, video: _film.video),
                      ),
                    ],
                  ),
                ),
              ),
              if (pictureHeight < height)
                Positioned.fill(
                  child: _SkyEdge(sky: sky, area: area),
                ),
              Positioned.fill(
                child: Snowfall(
                  isRunning: widget.isMoving,
                  count: isMobile ? 70 : 150,
                  color: look.snow,
                ),
              ),
              _greeting(frame),
              ..._bubbles(width, isMobile),
              Positioned(
                left: isMobile ? 20 : max(44, (width - 1510) / 2),
                top: isMobile ? 30 : 0,
                bottom: isMobile ? null : height * 0.07,
                width: isMobile ? width - 40 : min(width * 0.44, 640),
                child: Align(
                  alignment: Alignment.centerLeft,
                  heightFactor: isMobile ? 1 : null,
                  child: _Copy(
                    look: look,
                    onStart: widget.onStart,
                    width: width,
                  ),
                ),
              ),
              // 동작 줄이기를 켠 기기에서는 처음부터 움직이지 않아 버튼도 없다.
              if (!MediaQuery.disableAnimationsOf(context))
                Positioned(
                  right: isMobile ? 12 : 20,
                  bottom: isMobile ? 10 : 18,
                  child: IconButton(
                    onPressed: widget.onPause,
                    tooltip: widget.isPaused ? '움직임 다시 켜기' : '움직임 멈추기',
                    icon: Icon(
                      widget.isPaused ? Icons.play_arrow : Icons.pause,
                      size: 20,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(44, 44),
                      backgroundColor: look.button,
                      foregroundColor: look.buttonText,
                      side: BorderSide(color: look.buttonLine),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  /// 영상을 [area]에 꽉 차게 넣었을 때의 자리. 넘치는 만큼 [alignment] 쪽을 남긴다.
  static Rect _cover(Rect area, Alignment alignment) {
    final scale = max(
      area.width / _filmSize.width,
      area.height / _filmSize.height,
    );
    return alignment.inscribe(_filmSize * scale, area);
  }

  static const _filmSize = Size(1920, 1080);

  /// 두 캐릭터 머리 위의 새해 인사. 영상이 잘리는 만큼 자리도 함께 옮긴다.
  Widget _greeting(Rect frame) {
    final scale = frame.width / _filmSize.width;
    final isShown = _film.isGreeting || MediaQuery.disableAnimationsOf(context);
    return Positioned(
      left: frame.left + 1185 * scale,
      top: frame.top + 592 * scale,
      child: IgnorePointer(
        child: FractionalTranslation(
          translation: const Offset(-0.5, -0.5),
          child: AnimatedSlide(
            offset: Offset(0, isShown ? 0 : 0.18),
            duration: const Duration(milliseconds: 350),
            child: AnimatedOpacity(
              opacity: isShown ? 1 : 0,
              duration: const Duration(milliseconds: 350),
              child: GreetingBubble(scale: max(scale * 1.05, 15 / 31)),
            ),
          ),
        ),
      ),
    );
  }

  /// 말풍선은 집 둘레의 빈 하늘에 둔다. 그림 영역에 대한 비율로 자리를 잡는다.
  List<Widget> _bubbles(double width, bool isMobile) {
    final art = isMobile
        ? Rect.fromLTRB(
            10,
            widget.height - 74 - width * 0.63,
            width - 10,
            widget.height,
          )
        : _desktopArt(width);
    final size = isMobile ? 12.5 : (width * 0.0122).clamp(14.0, 20.0);
    Widget at({
      double? left,
      double? right,
      required double top,
      double delay = 0,
      required Widget child,
    }) => Positioned(
      left: left == null ? null : art.left + art.width * left,
      right: right == null ? null : width - art.right + art.width * right,
      top: art.top + art.height * top,
      child: Floating(isRunning: widget.isMoving, delay: delay, child: child),
    );
    return [
      at(
        left: isMobile ? 0 : -0.05,
        top: isMobile ? 0.18 : 0.11,
        // 휴대폰에서는 단지가 날아가는 길과 겹쳐서 그동안 숨긴다.
        child: AnimatedOpacity(
          opacity: isMobile && _film.isFlying ? 0 : 1,
          duration: const Duration(milliseconds: 400),
          child: SpeechBubble(
            icon: Icons.location_on,
            text: '동네 3곳 비교',
            size: size,
            tailOnRight: true,
          ),
        ),
      ),
      at(
        right: isMobile ? 0.01 : 0.07,
        top: 0.01,
        delay: 2.2,
        child: SpeechBubble(
          icon: Icons.description_outlined,
          text: '계약·정책 준비',
          size: size,
        ),
      ),
      at(
        right: isMobile ? 0 : 0.02,
        top: isMobile ? 0.21 : 0.19,
        delay: 4.1,
        child: SpeechBubble(
          icon: Icons.notifications_none,
          text: '내 일정 알림',
          size: size,
        ),
      ),
    ];
  }

  Rect _desktopArt(double width) {
    final left = max(56.0, (width - 1510) / 2);
    final right = max(24.0, (width - 1640) / 2);
    final column = (width - left - right) * 0.6;
    final artHeight = min(column * 1070 / 1536, widget.height * 0.96);
    return Rect.fromLTWH(
      width - right - column,
      widget.height - 6 - artHeight,
      column,
      artHeight,
    );
  }
}

/// 정지 그림 위에 영상을 겹친다. 영상이 없으면 그림만 보인다.
class _Picture extends StatelessWidget {
  const _Picture({required this.look, required this.video});
  final LandingLook look;
  final VideoPlayerController? video;

  @override
  Widget build(BuildContext context) => Stack(
    fit: StackFit.expand,
    children: [
      Image.asset(
        look.hero,
        fit: BoxFit.fill,
        semanticLabel: '초록 지붕 집 앞에서 달항아리를 닮은 단지와 한지로 접은 한지가 손을 잡고 있어요.',
      ),
      if (video case final video?)
        ExcludeSemantics(child: VideoPlayer(video, key: ObjectKey(video))),
    ],
  );
}

/// 그림 윗부분을 하늘로 덮어 경계를 흐린다.
/// 웹의 영상은 투명하게 깎을 수 없어서 위에 같은 하늘을 한 겹 더 칠한다.
class _SkyEdge extends StatelessWidget {
  const _SkyEdge({required this.sky, required this.area});
  final BoxDecoration sky;
  final Rect area;

  @override
  Widget build(BuildContext context) => IgnorePointer(
    child: ClipRect(
      clipper: _AreaClipper(area),
      child: ShaderMask(
        blendMode: BlendMode.dstIn,
        shaderCallback: (_) => const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Colors.black, Colors.transparent],
          stops: [0, 0.24],
        ).createShader(area),
        child: DecoratedBox(decoration: sky),
      ),
    ),
  );
}

class _AreaClipper extends CustomClipper<Rect> {
  const _AreaClipper(this.area);
  final Rect area;

  @override
  Rect getClip(Size size) =>
      // 1픽셀 위부터 덮어야 영상의 가장자리가 가는 줄로 비치지 않는다.
      Rect.fromLTRB(area.left, area.top - 1, area.right, area.bottom);

  @override
  bool shouldReclip(_AreaClipper old) => old.area != area;
}

class _Copy extends StatelessWidget {
  const _Copy({required this.look, required this.onStart, required this.width});
  final LandingLook look;
  final VoidCallback onStart;
  final double width;

  @override
  Widget build(BuildContext context) {
    final isMobile = width < Breakpoints.mobile;
    final titleSize = isMobile
        ? (width * 0.088).clamp(28.0, 40.0)
        : (width * 0.045).clamp(36.0, 72.0);
    return Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        LandingEyebrow(
          look: look,
          size: isMobile ? 16 : (width * 0.0155).clamp(17.0, 25.0),
        ),
        SizedBox(height: isMobile ? 14 : 22),
        Semantics(
          header: true,
          child: KoText(
            '첫 독립, 어디서\n시작할지 같이 찾아요',
            style: TextStyle(
              fontSize: titleSize,
              height: 1.2,
              letterSpacing: titleSize * -0.036,
              fontWeight: FontWeight.w800,
              color: look.title,
            ),
          ),
        ),
        SizedBox(height: isMobile ? 10 : 18),
        KoText(
          '예산과 통근시간으로 동네를 찾고,\n계약부터 지원 정책까지 함께 준비해요.',
          style: TextStyle(
            fontSize: isMobile ? 15 : (width * 0.0145).clamp(16.0, 23.0),
            height: 1.62,
            color: look.body,
          ),
        ),
        SizedBox(height: isMobile ? 16 : 28),
        Wrap(
          spacing: 12,
          runSpacing: 8,
          children: [
            FilledButton.icon(
              onPressed: onStart,
              iconAlignment: IconAlignment.end,
              icon: const Icon(Icons.keyboard_arrow_down, size: 22),
              label: const Text('시작하기'),
              style: _large(isMobile),
            ),
            OutlinedButton.icon(
              onPressed: () => showInfoDialog(
                context,
                title: '서비스 영상',
                message: '영상은 준비 중이에요. 화면이 다 만들어지면 이 자리에서 볼 수 있어요.',
              ),
              icon: const Icon(Icons.play_arrow_rounded, size: 22),
              label: const Text('서비스 영상 보기'),
              style: _large(isMobile).merge(landingOutlined(look)),
            ),
          ],
        ),
      ],
    );
  }

  static ButtonStyle _large(bool isMobile) => ButtonStyle(
    minimumSize: WidgetStatePropertyAll(Size(48, isMobile ? 46 : 52)),
    padding: WidgetStatePropertyAll(
      EdgeInsets.symmetric(horizontal: isMobile ? 14 : 22),
    ),
    textStyle: WidgetStatePropertyAll(
      TextStyle(
        fontFamily: 'Pretendard',
        fontSize: isMobile ? 15 : 17,
        fontWeight: FontWeight.w700,
      ),
    ),
  );
}
