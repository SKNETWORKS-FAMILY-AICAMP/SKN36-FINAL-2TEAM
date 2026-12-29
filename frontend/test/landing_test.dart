import 'dart:async';

import 'package:escapehome/app/landing_look.dart';
import 'package:escapehome/screens/ui_001_home/landing_film.dart';
import 'package:escapehome/screens/ui_001_home/service_film.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:video_player/video_player.dart';
import 'package:video_player_platform_interface/video_player_platform_interface.dart';

import 'helpers.dart';

/// 진짜 영상 대신 5초짜리 영상이 있는 것처럼 움직인다.
class FakeVideoPlatform extends VideoPlayerPlatform {
  FakeVideoPlatform({this.isBroken = false});

  bool isBroken;
  final opened = <String>[];
  final playing = <int>{};
  final muted = <int>{};
  final _events = <int, StreamController<VideoEvent>>{};
  Duration position = Duration.zero;

  /// 지금 영상을 끝까지 튼다.
  void finish() {
    position = const Duration(seconds: 5);
    _events[opened.length]!.add(
      VideoEvent(eventType: VideoEventType.completed),
    );
  }

  @override
  Future<void> init() async {}

  @override
  Future<int?> createWithOptions(VideoCreationOptions options) async {
    opened.add(options.dataSource.asset!.split('/').last);
    position = Duration.zero;
    final events = _events[opened.length] = StreamController<VideoEvent>(
      // 정리가 테스트의 시간 안에서 끝나게 한다.
      onCancel: () async {},
    );
    if (isBroken) {
      events.addError(PlatformException(code: 'x', message: '틀 수 없음'));
    } else {
      events.add(
        VideoEvent(
          eventType: VideoEventType.initialized,
          duration: const Duration(seconds: 5),
          size: const Size(1920, 1080),
        ),
      );
    }
    return opened.length;
  }

  @override
  Stream<VideoEvent> videoEventsFor(int playerId) => _events[playerId]!.stream;

  @override
  Future<void> play(int playerId) async => playing.add(playerId);

  @override
  Future<void> pause(int playerId) async => playing.remove(playerId);

  @override
  Future<void> dispose(int playerId) async => playing.remove(playerId);

  @override
  Future<void> setVolume(int playerId, double volume) async {
    volume == 0 ? muted.add(playerId) : muted.remove(playerId);
  }

  @override
  Future<void> setLooping(int playerId, bool looping) async {}

  @override
  Future<void> setPlaybackSpeed(int playerId, double speed) async {}

  @override
  Future<void> setMixWithOthers(bool mixWithOthers) async {}

  @override
  Future<void> setPreventsDisplaySleepDuringVideoPlayback(
    int playerId,
    bool prevents,
  ) async {}

  @override
  Future<void> seekTo(int playerId, Duration to) async => position = to;

  @override
  Future<Duration> getPosition(int playerId) async => position;

  @override
  Widget buildViewWithOptions(VideoViewOptions options) => const SizedBox();
}

FakeVideoPlatform useFakeVideo({bool isBroken = false}) =>
    VideoPlayerPlatform.instance = FakeVideoPlatform(isBroken: isBroken);

/// 랜딩은 계속 움직여서 pumpAndSettle이 끝나지 않는다. 필요한 만큼만 돌린다.
Future<void> run(WidgetTester tester, [int milliseconds = 300]) async {
  for (var passed = 0; passed < milliseconds; passed += 100) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

Future<void> openMovingLanding(WidgetTester tester, Size size) async {
  await pumpApp(tester, size: size, isStill: false);
  await run(tester);
}

void main() {
  group('랜딩 영상', () {
    late LandingFilm film;

    /// 끝나기 전에 정리해야 남은 타이머로 테스트가 실패하지 않는다.
    void filmTest(String name, Future<void> Function(WidgetTester) body) =>
        testWidgets(name, (tester) async {
          film = LandingFilm();
          await body(tester);
          film.dispose();
          await tester.pump();
        });

    filmTest('밤에는 인사와 보름달을 쉬어 가며 번갈아 튼다', (tester) async {
      final platform = useFakeVideo();
      film.update(look: LandingLook.night, isRunning: true);
      await run(tester);
      expect(platform.opened, ['landing_night.mp4']);
      expect(platform.playing, {1});
      expect(platform.muted, {1}, reason: '소리를 꺼야 브라우저가 틀어 준다');
      expect(film.video, isNull, reason: '첫 장면이 나오기 전에는 정지 그림');

      platform.position = const Duration(seconds: 1);
      await run(tester);
      expect(film.video, isNotNull);
      expect(film.isGreeting, isTrue);

      platform.position = const Duration(seconds: 4);
      await run(tester);
      expect(film.isGreeting, isFalse);

      platform.finish();
      await run(tester, 9000);
      expect(platform.opened, hasLength(1), reason: '10초를 쉰다');
      await run(tester, 1500);
      expect(platform.opened.last, 'landing_night_moon.mp4');

      platform.position = const Duration(seconds: 1);
      await run(tester);
      expect(film.isFlying, isTrue);
      expect(film.isGreeting, isFalse, reason: '날아갈 때는 인사말이 없다');

      platform.finish();
      await run(tester, 10500);
      expect(platform.opened.last, 'landing_night.mp4');
    });

    filmTest('낮에는 같은 영상을 다시 튼다', (tester) async {
      final platform = useFakeVideo();
      film.update(look: LandingLook.day, isRunning: true);
      await run(tester);
      platform.finish();
      await run(tester);
      expect(platform.playing, isEmpty);
      await run(tester, 10500);
      expect(platform.opened, ['landing_day.mp4']);
      expect(platform.playing, {1});
      expect(platform.position, Duration.zero);
    });

    filmTest('보이지 않으면 멈추고, 처음부터 안 보이면 받지 않는다', (tester) async {
      final platform = useFakeVideo();
      film.update(look: LandingLook.day, isRunning: false);
      await run(tester);
      expect(platform.opened, isEmpty);

      film.update(look: LandingLook.day, isRunning: true);
      await run(tester);
      film.update(look: LandingLook.day, isRunning: false);
      await run(tester);
      expect(platform.playing, isEmpty);

      film.update(look: LandingLook.day, isRunning: true);
      platform.finish();
      await run(tester);
      film.update(look: LandingLook.day, isRunning: false);
      await run(tester, 11000);
      expect(platform.playing, isEmpty, reason: '쉬는 중에 가려지면 다시 틀지 않는다');
    });

    filmTest('밤이 되면 밤 영상으로 바꾼다', (tester) async {
      final platform = useFakeVideo();
      film.update(look: LandingLook.day, isRunning: true);
      await run(tester);
      film.update(look: LandingLook.night, isRunning: true);
      await run(tester);
      expect(platform.opened, ['landing_day.mp4', 'landing_night.mp4']);
      expect(platform.playing, {2});
    });

    filmTest('틀 수 없으면 정지 그림을 그대로 둔다', (tester) async {
      final platform = useFakeVideo(isBroken: true);
      film.update(look: LandingLook.day, isRunning: true);
      await run(tester, 12000);
      expect(film.video, isNull);
      expect(platform.opened, hasLength(1));
      expect(tester.takeException(), isNull);
    });
  });

  for (final size in [webSize, mobileSize]) {
    testWidgets('멈춤 버튼으로 움직임을 끄고 켠다 (${size.width.toInt()})', (tester) async {
      final platform = useFakeVideo();
      await openMovingLanding(tester, size);
      expect(platform.playing, hasLength(1));

      await tester.tap(find.byTooltip('움직임 멈추기'));
      await run(tester, 1500);
      expect(platform.playing, isEmpty);
      expect(tester.hasRunningAnimations, isFalse, reason: '눈과 말풍선도 멈춘다');

      await tester.tap(find.byTooltip('움직임 다시 켜기'));
      await run(tester);
      expect(platform.playing, hasLength(1));
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets('챗봇 고르기로 내려가면 영상이 멈추고, 올라오면 다시 튼다', (tester) async {
    final platform = useFakeVideo();
    await openMovingLanding(tester, webSize);
    await tester.tap(find.text('시작하기'));
    await run(tester, 1500);
    expect(platform.playing, isEmpty);

    tester
        .state<ScrollableState>(find.byType(Scrollable).first)
        .position
        .jumpTo(0);
    await run(tester);
    expect(platform.playing, hasLength(1));
  });

  testWidgets('휠을 연달아 굴려도 중간에 서지 않고 다음 화면까지 간다', (tester) async {
    useFakeVideo();
    await openMovingLanding(tester, webSize);
    final position = tester
        .state<ScrollableState>(find.byType(Scrollable).first)
        .position;
    final mouse = TestPointer(1, PointerDeviceKind.mouse)
      ..hover(tester.getCenter(find.byType(Scrollable).first));

    Future<void> roll(double delta) async {
      for (var i = 0; i < 6; i++) {
        await tester.sendEventToBinding(mouse.scroll(Offset(0, delta)));
        await tester.pump(const Duration(milliseconds: 80));
      }
      await run(tester, 1200);
    }

    await roll(100);
    expect(position.pixels, position.maxScrollExtent);
    await roll(-100);
    expect(position.pixels, 0);
  });

  group('서비스 영상', () {
    Future<void> openFilm(WidgetTester tester) async {
      await tester.tap(find.text('서비스 영상 보기'));
      await run(tester, 600);
    }

    testWidgets('소리와 함께 틀고, 보는 동안 랜딩 영상은 쉰다', (tester) async {
      final platform = useFakeVideo();
      await openMovingLanding(tester, webSize);
      expect(platform.playing, {1});

      await openFilm(tester);
      expect(platform.opened.last, 'service_film.mp4');
      expect(platform.playing, {2}, reason: '랜딩 영상은 멈춘다');
      expect(platform.muted, isNot(contains(2)));

      await tester.tap(find.byTooltip('창 닫기'));
      await run(tester, 600);
      expect(platform.playing, {1}, reason: '닫으면 소리가 남지 않고 랜딩이 이어진다');
      expect(tester.takeException(), isNull);
    });

    testWidgets('멈추고, 소리를 끄고, 끝나면 처음부터 다시 본다', (tester) async {
      final platform = useFakeVideo();
      await pumpApp(tester);
      await openFilm(tester);

      await tester.sendKeyEvent(LogicalKeyboardKey.space);
      await run(tester);
      expect(platform.playing, isEmpty, reason: '창을 열면 재생 버튼에 초점이 있다');
      await tester.tap(find.byTooltip('영상 재생'));
      await run(tester);
      expect(platform.playing, {1});

      await tester.tap(find.byTooltip('소리 끄기'));
      await run(tester);
      expect(platform.muted, {1});
      await tester.tap(find.byTooltip('소리 켜기'));
      await run(tester);
      expect(platform.muted, isEmpty);

      platform.finish();
      await run(tester);
      expect(find.text('0:05 / 0:05'), findsOneWidget);
      await tester.tap(find.byTooltip('처음부터 다시 보기'));
      await run(tester);
      expect(platform.playing, {1});
      expect(platform.position, Duration.zero);
    });

    testWidgets('막대를 눌러 원하는 곳으로 옮긴다', (tester) async {
      final platform = useFakeVideo();
      await pumpApp(tester);
      await openFilm(tester);
      await tester.tap(find.byType(Slider));
      await run(tester);
      expect(platform.position.inMilliseconds, closeTo(2500, 50));
    });

    testWidgets('웹에서는 재생하는 동안 화면을 다시 그리지 않는다', (tester) async {
      final platform = useFakeVideo();
      await tester.pumpWidget(
        const MaterialApp(
          home: Scaffold(body: ServiceFilm(usesBrowserControls: true)),
        ),
      );
      await run(tester);
      expect(platform.playing, {1});
      expect(find.byType(VideoPlayer), findsOneWidget);
      expect(find.byType(Slider), findsNothing);

      platform.position = const Duration(seconds: 2);
      // 재생 위치가 바뀌는 0.1초보다 길게 기다려도 그릴 것이 없어야 한다.
      await tester.pump(const Duration(milliseconds: 250));
      expect(tester.binding.hasScheduledFrame, isFalse);
    });

    testWidgets('틀 수 없으면 알리고, 다시 열면 직접 눌러 튼다', (tester) async {
      final platform = useFakeVideo(isBroken: true);
      await pumpApp(tester);
      await openFilm(tester);
      expect(findKo('영상을 틀지 못했어요.'), findsOneWidget);

      platform.isBroken = false;
      await tester.tap(find.text('다시 불러오기'));
      await run(tester);
      expect(findKo('영상을 틀지 못했어요.'), findsNothing);
      expect(platform.playing, isEmpty);
      await tester.tap(find.byTooltip('영상 재생'));
      await run(tester);
      expect(platform.playing, {2});
      expect(tester.takeException(), isNull);
    });

    for (final size in const [
      Size(1920, 1080),
      webSize,
      mobileSize,
      Size(320, 568),
      Size(844, 390),
    ]) {
      testWidgets('$size에서 창이 넘치지 않는다', (tester) async {
        useFakeVideo();
        await pumpApp(tester, size: size);
        await tester.ensureVisible(find.text('서비스 영상 보기'));
        await openFilm(tester);
        final film = tester.getSize(find.byType(ServiceFilm));
        expect(film.width, lessThan(size.width));
        expect(find.byTooltip('영상 멈추기').hitTestable(), findsOneWidget);
        expect(tester.takeException(), isNull);
      });
    }
  });

  testWidgets('동작 줄이기를 켜면 영상을 받지 않고 버튼도 없다', (tester) async {
    final platform = useFakeVideo();
    await pumpApp(tester);
    expect(platform.opened, isEmpty);
    expect(find.byTooltip('움직임 멈추기'), findsNothing);
    expect(find.text('새해 복 많이 받으세요'), findsOneWidget);
  });

  for (final size in const [
    Size(1440, 900),
    Size(1920, 1080),
    Size(2560, 1300),
    Size(3440, 1300),
    Size(3840, 2000),
    Size(5520, 2300),
  ]) {
    testWidgets('$size에서 두 챗봇이 대칭이고 글이나 가운데 선에 닿지 않는다', (tester) async {
      useFakeVideo();
      await pumpApp(tester, size: size);
      final width = size.width;
      final danji = find.bySemanticsLabel('지도를 펼쳐 든 단지');
      final hanji = find.bySemanticsLabel('체크리스트를 든 한지');
      final outerLeft = tester.getTopLeft(find.text('추천 챗봇')).dx;
      final outerRight = width - tester.getTopRight(hanji).dx;
      // 가장 바깥 여백은 56px 차이로 맞춘다. 초롱 옆 그림 여백이 그만큼 있다.
      expect(outerLeft - outerRight, closeTo(56, 1));
      expect(tester.getTopRight(danji).dx, closeTo(width / 2, 1));
      expect(tester.getSize(danji), tester.getSize(hanji));
      expect(
        tester.getTopLeft(find.text('도우미 챗봇')).dx,
        closeTo(width / 2 + 64, 1),
      );
      // 그림 원본(2096px)에서 달의 왼쪽 끝은 1400px, 보따리의 왼쪽 끝은 1365px이다.
      final scale = tester.getSize(danji).width / 2096;
      double at(Finder scene, double x) =>
          tester.getTopLeft(scene).dx + x * scale;
      expect(
        at(danji, 1400),
        greaterThan(tester.getTopRight(find.text('나에게 맞는 동네 찾기')).dx),
      );
      expect(at(hanji, 1365), greaterThan(width / 2 + 64));
      expect(tester.takeException(), isNull);
    });
  }
}
