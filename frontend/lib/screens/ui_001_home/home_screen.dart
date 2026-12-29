import 'package:flutter/gestures.dart';
import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/landing_look.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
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
  final _scroll = ScrollController();
  final _choicesKey = GlobalKey();
  late final AppLifecycleListener _lifecycle;
  bool _moving = false;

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
    _moving = true;
    await _scroll.animateTo(
      offset,
      duration: const Duration(milliseconds: 720),
      curve: Curves.easeInOutCubic,
    );
    // 트랙패드는 손을 뗀 뒤에도 신호를 보내므로 잠깐 더 막는다.
    await Future<void>.delayed(const Duration(milliseconds: 180));
    _moving = false;
  }

  /// 두 화면 사이에서는 휠 한 번에 한 화면씩 옮긴다. 그 밖에는 평소처럼 스크롤한다.
  void _onWheel(PointerSignalEvent event) {
    if (event is! PointerScrollEvent) return;
    final down = event.scrollDelta.dy > 0;
    final top = _choicesTop;
    final offset = _scroll.offset;
    final between = down ? offset < top - 4 : offset > 4 && offset <= top + 4;
    if (!_moving && !between) return;
    // 안쪽에서 먼저 받으면 스크롤 화면이 같은 휠로 또 움직이지 않는다.
    GestureBinding.instance.pointerSignalResolver.register(event, (_) {
      if (!_moving) _moveTo(down ? top : 0);
    });
  }

  Future<void> _openFilm() async {
    setState(() => _isWatching = true);
    await showServiceFilm(context);
    if (mounted) setState(() => _isWatching = false);
  }

  @override
  Widget build(BuildContext context) {
    final look = LandingLook.at(DateTime.now());
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    final canMove =
        !_isPaused &&
        !_isHidden &&
        !_isWatching &&
        !MediaQuery.disableAnimationsOf(context);
    final chat = AppScope.of(context).recommendChat;
    return LayoutBuilder(
      builder: (context, constraints) => SingleChildScrollView(
        controller: _scroll,
        child: Listener(
          onPointerSignal: isMobile ? null : _onWheel,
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
