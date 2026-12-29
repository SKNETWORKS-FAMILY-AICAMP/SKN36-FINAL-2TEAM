import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/landing_look.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../platform/screen_slide.dart';
import 'home_choice.dart';
import 'home_hero.dart';
import 'service_film.dart';

/// UI-001 랜딩. 위 화면은 서비스 소개, 아래 화면은 두 챗봇 고르기다.
class HomeScreen extends StatefulWidget {
  const HomeScreen({super.key});

  @override
  State<HomeScreen> createState() => _HomeScreenState();
}

class _HomeScreenState extends State<HomeScreen> {
  late final _scroll = _LandingScroll(_onWheel);
  final _choicesKey = GlobalKey();
  late final AppLifecycleListener _lifecycle;
  bool _moving = false;

  static const _moveTime = Duration(milliseconds: 720);
  static const _moveCurve = Curves.easeInOutCubic;

  /// 사용자가 랜딩의 움직임을 멈췄는지.
  bool _isPaused = false;
  bool _isHidden = false;

  /// 서비스 영상 창이 열려 있는지. 뒤에서 랜딩 영상까지 함께 움직이지 않게 한다.
  bool _isWatching = false;
  bool _seesHero = true;
  bool _seesChoices = false;

  @override
  void initState() {
    super.initState();
    _scroll.addListener(_onScroll);
    // 다른 탭이나 앱을 보는 동안에는 영상을 틀지 않는다.
    _lifecycle = AppLifecycleListener(
      onHide: () => setState(() => _isHidden = true),
      onShow: () => setState(() => _isHidden = false),
    );
  }

  @override
  void dispose() {
    _lifecycle.dispose();
    _scroll.dispose();
    super.dispose();
  }

  void _onScroll() {
    final offset = _scroll.offset;
    final top = _choicesTop;
    final seesHero = offset < top - 80;
    final seesChoices = offset + _scroll.position.viewportDimension > top;
    if (seesHero == _seesHero && seesChoices == _seesChoices) return;
    setState(() {
      _seesHero = seesHero;
      _seesChoices = seesChoices;
    });
  }

  bool get _isMobile => MediaQuery.sizeOf(context).width < Breakpoints.mobile;

  /// 아래 화면이 시작하는 스크롤 위치.
  double get _choicesTop {
    final box = _choicesKey.currentContext!.findRenderObject()! as RenderBox;
    final top = box.localToGlobal(
      Offset.zero,
      ancestor: context.findRenderObject(),
    );
    return (_scroll.offset + top.dy).clamp(0, _scroll.position.maxScrollExtent);
  }

  Future<void> _moveTo(double offset) async {
    if (MediaQuery.disableAnimationsOf(context)) {
      return _scroll.jumpTo(offset);
    }
    if (_moving || offset == _scroll.offset) return;
    _moving = true;
    final box = context.findRenderObject()! as RenderBox;
    // 좁은 화면은 그릴 것이 적어 끊기지 않고, 아래쪽 메뉴까지 밀리므로 맡기지 않는다.
    final isSlid =
        !_isMobile &&
        await slideScreen(
          distance: offset - _scroll.offset,
          headerHeight: box.localToGlobal(Offset.zero).dy,
          duration: _moveTime,
          curve: _moveCurve,
          jump: () => _scroll.jumpTo(offset),
        );
    if (!mounted) return;
    if (!isSlid) {
      await _scroll.animateTo(offset, duration: _moveTime, curve: _moveCurve);
    }
    // 트랙패드는 손을 뗀 뒤에도 신호를 보내므로 잠깐 더 막는다.
    await Future<void>.delayed(const Duration(milliseconds: 180));
    _moving = false;
  }

  /// 두 화면 사이에서는 휠 한 번에 한 화면씩 옮긴다. 옮기는 중에 더 굴린 휠은 버린다.
  /// 여기서 처리했으면 true를 주고, 그 밖에는 평소처럼 스크롤하게 둔다.
  bool _onWheel(double delta) {
    if (_moving) return true;
    if (_isMobile || delta == 0) return false;
    final down = delta > 0;
    final top = _choicesTop;
    final offset = _scroll.offset;
    final between = down ? offset < top - 4 : offset > 4 && offset <= top + 4;
    if (between) _moveTo(down ? top : 0);
    return between;
  }

  Future<void> _openFilm() async {
    setState(() => _isWatching = true);
    await showServiceFilm(context);
    if (mounted) setState(() => _isWatching = false);
  }

  @override
  Widget build(BuildContext context) {
    final look = LandingLook.at(DateTime.now());
    final isMobile = _isMobile;
    final canMove =
        !_isPaused &&
        !_isHidden &&
        !_isWatching &&
        !MediaQuery.disableAnimationsOf(context);
    final chat = AppScope.of(context).recommendChat;
    return LayoutBuilder(
      // 스크롤 막대가 나타났다 사라지는 동안 웹은 화면 전체를 다시 그려 끊긴다.
      builder: (context, constraints) => ScrollConfiguration(
        behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
        child: SingleChildScrollView(
          controller: _scroll,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              HomeHero(
                look: look,
                height: constraints.maxHeight.clamp(
                  isMobile ? 600 : 520,
                  double.infinity,
                ),
                isMoving: canMove && _seesHero,
                isPaused: _isPaused,
                onPause: () => setState(() => _isPaused = !_isPaused),
                onStart: () => _moveTo(_choicesTop),
                onFilm: _openFilm,
              ),
              HomeChoices(
                key: _choicesKey,
                look: look,
                height: constraints.maxHeight,
                isMoving: canMove && _seesChoices,
                onFind: () => context.go(AppRoutes.recommend),
                onFindExample: () {
                  chat.startWith(ConditionKey.destination, '강남역');
                  context.go(AppRoutes.recommend);
                },
                onHelp: () => context.go(AppRoutes.assistant),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// 휠을 [onWheel]에 먼저 물어보는 스크롤. 스크롤이 저절로 움직이는 동안에는 안쪽
/// 화면이 휠을 받지 못해서, 이어 굴린 휠이 움직임을 끊지 않게 하려면 여기서 받아야 한다.
class _LandingScroll extends ScrollController {
  _LandingScroll(this.onWheel);

  /// 휠을 처리했으면 true. 그러면 평소의 스크롤을 하지 않는다.
  final bool Function(double delta) onWheel;

  @override
  ScrollPosition createScrollPosition(
    ScrollPhysics physics,
    ScrollContext context,
    ScrollPosition? oldPosition,
  ) => _LandingPosition(
    onWheel: onWheel,
    physics: physics,
    context: context,
    oldPosition: oldPosition,
  );
}

class _LandingPosition extends ScrollPositionWithSingleContext {
  _LandingPosition({
    required this.onWheel,
    required super.physics,
    required super.context,
    super.oldPosition,
  });

  final bool Function(double delta) onWheel;

  @override
  void pointerScroll(double delta) {
    if (!onWheel(delta)) super.pointerScroll(delta);
  }
}
