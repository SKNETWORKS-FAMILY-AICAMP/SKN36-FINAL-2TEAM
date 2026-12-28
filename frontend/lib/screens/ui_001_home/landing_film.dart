import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:video_player/video_player.dart';

import '../../app/landing_look.dart';

/// 랜딩 영상을 한 번 틀고, 잠시 쉰 뒤 다음 영상을 튼다.
/// 모든 영상은 처음과 끝이 정지 그림과 같은 자세라서 그림과 이어져 보인다.
class LandingFilm extends ChangeNotifier {
  /// 계속 움직이면 어지러워서 영상 사이에 쉬는 시간.
  static const rest = Duration(seconds: 10);

  /// 첫 영상에서 손을 흔드는 동안만 인사말을 보인다.
  static const _greetFrom = Duration(milliseconds: 500);
  static const _greetTo = Duration(milliseconds: 3700);

  LandingLook? _look;
  VideoPlayerController? _video;
  Timer? _rest;
  int _index = 0;
  bool _isRunning = false;
  (bool, bool, bool)? _shown;

  VideoPlayerValue? get _value => _video?.value;

  bool get _hasPicture =>
      (_value?.isInitialized ?? false) && _value!.position > Duration.zero;

  /// 화면에 보일 영상. 첫 장면이 준비되기 전이나 틀 수 없을 때는 null이다.
  VideoPlayerController? get video => _hasPicture ? _video : null;

  bool get isGreeting =>
      _hasPicture &&
      _index == 0 &&
      _value!.position >= _greetFrom &&
      _value!.position < _greetTo;

  /// 단지가 보름달로 날아갔다 돌아오는 중인지.
  bool get isFlying => _hasPicture && _index == 1 && !_value!.isCompleted;

  /// 화면에 보일 때만 [isRunning]을 true로 준다. 그 전에는 영상을 받지도 않는다.
  void update({required LandingLook look, required bool isRunning}) {
    if (look != _look) {
      _look = look;
      _index = 0;
      _close();
    }
    if (isRunning == _isRunning && (_video != null || !isRunning)) return;
    _isRunning = isRunning;
    if (isRunning) {
      _play();
    } else {
      _rest?.cancel();
      _rest = null;
      _video?.pause();
    }
  }

  void _play() {
    final video = _video;
    if (video == null) {
      _open();
    } else if (video.value.isCompleted) {
      _restThenNext();
    } else if (video.value.isInitialized) {
      video.play();
    }
  }

  Future<void> _open() async {
    final video = VideoPlayerController.asset(
      _look!.films[_index],
      // 소리가 없는 영상이라 듣고 있던 음악을 멈추지 않는다.
      videoPlayerOptions: VideoPlayerOptions(mixWithOthers: true),
    );
    _video = video;
    try {
      // 브라우저는 소리를 끈 영상만 저절로 틀어 준다.
      await video.setVolume(0);
      await video.initialize();
    } on PlatformException {
      // 틀 수 없으면 정지 그림을 그대로 둔다.
      return;
    }
    if (video != _video) return;
    video.addListener(_onChanged);
    if (_isRunning) await video.play();
  }

  void _onChanged() {
    if (_value!.isCompleted && _isRunning) _restThenNext();
    final now = (_hasPicture, isGreeting, isFlying);
    if (now == _shown) return;
    _shown = now;
    notifyListeners();
  }

  void _restThenNext() => _rest ??= Timer(rest, () {
    _rest = null;
    if (_look!.films.length == 1) {
      _video!.play();
      return;
    }
    _index = (_index + 1) % _look!.films.length;
    _close();
    notifyListeners();
    _open();
  });

  void _close() {
    _rest?.cancel();
    _rest = null;
    _video?.dispose();
    _video = null;
    _shown = null;
  }

  @override
  void dispose() {
    _close();
    super.dispose();
  }
}
