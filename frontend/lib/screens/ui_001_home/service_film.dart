import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:flutter/semantics.dart' show SemanticsBinding;
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:video_player/video_player.dart';

import '../../app/theme.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';

const _film = 'assets/videos/service_film.mp4';
const _poster = 'assets/images/service_film.webp';

/// 랜딩의 "서비스 영상 보기"로 여는 54초 소개 영상 창.
Future<void> showServiceFilm(BuildContext context) {
  // 영상이 창 안에 다 보이게, 낮은 화면에서는 제목과 조절 줄을 뺀 높이에 맞춘다.
  final filmHeight = MediaQuery.sizeOf(context).height - 230;
  return showAppDialog<void>(
    context,
    title: '서비스 영상',
    maxWidth: (filmHeight * 16 / 9 + 44).clamp(360, 1040),
    children: [
      ServiceFilm(
        // 화면 읽기 기능을 켜면 창이 영상을 덮어 브라우저 막대를 누를 수 없다.
        usesBrowserControls:
            kIsWeb && !SemanticsBinding.instance.semanticsEnabled,
      ),
    ],
  );
}

class ServiceFilm extends StatefulWidget {
  const ServiceFilm({super.key, this.usesBrowserControls = false});

  /// 재생 막대를 브라우저가 그리는지. 웹에서 우리 막대를 쓰면 재생 위치를 따라
  /// 1초에 10번 화면 전체를 다시 그려서, 4K 화면에서 영상이 끊긴다.
  final bool usesBrowserControls;

  @override
  State<ServiceFilm> createState() => _ServiceFilmState();
}

/// 영상 자리의 모양을 바꾸는 값. 자주 바뀌는 재생 위치는 넣지 않는다.
typedef _FilmLook = ({
  bool canPlay,
  bool hasFailed,
  bool hasPicture,
  bool isWaiting,
});

class _ServiceFilmState extends State<ServiceFilm> {
  late VideoPlayerController _video;
  late _FilmLook _look;

  @override
  void initState() {
    super.initState();
    if (widget.usesBrowserControls) {
      HardwareKeyboard.instance.addHandler(_closeOnEscape);
    }
    _open();
  }

  @override
  void dispose() {
    HardwareKeyboard.instance.removeHandler(_closeOnEscape);
    _video.dispose();
    super.dispose();
  }

  Future<void> _open({bool isAutoPlay = true}) async {
    final video = _video = VideoPlayerController.asset(
      _film,
      videoPlayerOptions: VideoPlayerOptions(
        webOptions: VideoPlayerWebOptions(
          controls: widget.usesBrowserControls
              ? const VideoPlayerWebOptionsControls.enabled(
                  allowDownload: false,
                  allowPictureInPicture: false,
                )
              : const VideoPlayerWebOptionsControls.disabled(),
        ),
      ),
    );
    _look = _lookOf(video.value);
    video.addListener(_updateLook);
    try {
      await video.initialize();
    } on PlatformException {
      // 실패는 video.value.hasError에 남고, 화면이 그 값을 보고 다시 할 방법을 보여 준다.
      return;
    }
    if (mounted && video == _video && isAutoPlay) await video.play();
  }

  /// 브라우저 막대를 누르면 초점이 창을 벗어나서, 창이 스스로 Esc를 받지 못한다.
  bool _closeOnEscape(KeyEvent event) {
    if (event is! KeyDownEvent ||
        event.logicalKey != LogicalKeyboardKey.escape ||
        FocusScope.of(context).hasFocus) {
      return false;
    }
    Navigator.maybePop(context);
    return true;
  }

  _FilmLook _lookOf(VideoPlayerValue value) {
    final canPlay = value.isInitialized && !value.hasError;
    return (
      canPlay: canPlay,
      hasFailed: value.hasError,
      // 브라우저 막대는 영상 위에 있어서, 틀기 전에도 영상이 보여야 누를 수 있다.
      hasPicture:
          canPlay &&
          (widget.usesBrowserControls || value.position > Duration.zero),
      // 재생 중의 기다림은 브라우저 막대가 스스로 보여 준다.
      isWaiting:
          !value.hasError &&
          (!value.isInitialized ||
              value.isBuffering && !widget.usesBrowserControls),
    );
  }

  void _updateLook() {
    final look = _lookOf(_video.value);
    if (look != _look) setState(() => _look = look);
  }

  /// 소리 있는 영상을 저절로 틀지 못하게 막는 브라우저도 있다.
  /// 그래서 다시 열 때는 사용자가 재생 버튼을 직접 누르게 한다.
  void _retry() {
    _video.dispose();
    setState(() {
      _open(isAutoPlay: false);
    });
  }

  void _togglePlay() => _video.value.isPlaying ? _video.pause() : _video.play();

  void _toggleSound() => _video.setVolume(_video.value.volume > 0 ? 0 : 1);

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      AspectRatio(
        aspectRatio: 16 / 9,
        child: ClipRRect(
          borderRadius: BorderRadius.circular(12),
          child: _buildScreen(),
        ),
      ),
      const SizedBox(height: 8),
      if (_look.hasFailed)
        _Failed(onRetry: _retry)
      else if (!widget.usesBrowserControls)
        ValueListenableBuilder(
          valueListenable: _video,
          builder: (context, value, _) => _Controls(
            value: value,
            onPlay: _look.canPlay ? _togglePlay : null,
            onSound: _look.canPlay ? _toggleSound : null,
            onSeek: _look.canPlay ? _video.seekTo : null,
          ),
        ),
      const KoText(
        '말소리 없이 배경음악만 나와요. 동네 숫자는 실제 자료로 계산했고, 조건과 일정은 예시예요.',
        style: TextStyle(fontSize: 14, height: 1.5, color: AppColors.muted),
      ),
    ],
  );

  Widget _buildScreen() {
    final screen = Stack(
      fit: StackFit.expand,
      children: [
        Image.asset(_poster, fit: BoxFit.cover, excludeFromSemantics: true),
        // 우리 막대를 쓸 때는 영상이 누르기를 가져가지 않게 비켜 둔다.
        if (_look.hasPicture)
          IgnorePointer(
            ignoring: !widget.usesBrowserControls,
            child: VideoPlayer(_video),
          ),
        if (_look.isWaiting) const Center(child: CircularProgressIndicator()),
      ],
    );
    const label = '서비스 소개 영상. 예산과 통근시간으로 동네를 찾고 계약과 정책을 준비하는 모습';
    // 브라우저 막대를 누르고 읽을 수 있게, 영상을 다른 것으로 덮지 않는다.
    if (widget.usesBrowserControls) {
      return Semantics(container: true, label: label, child: screen);
    }
    return GestureDetector(
      onTap: _look.canPlay ? _togglePlay : null,
      child: Semantics(
        image: true,
        label: label,
        child: ExcludeSemantics(child: screen),
      ),
    );
  }
}

class _Controls extends StatelessWidget {
  const _Controls({
    required this.value,
    required this.onPlay,
    required this.onSound,
    required this.onSeek,
  });

  final VideoPlayerValue value;
  final VoidCallback? onPlay;
  final VoidCallback? onSound;
  final ValueChanged<Duration>? onSeek;

  @override
  Widget build(BuildContext context) {
    final total = value.duration.inMilliseconds.toDouble();
    final now = min(value.position.inMilliseconds.toDouble(), total);
    final (playIcon, playLabel) = value.isPlaying
        ? (Icons.pause_rounded, '영상 멈추기')
        : value.isCompleted
        ? (Icons.replay_rounded, '처음부터 다시 보기')
        : (Icons.play_arrow_rounded, '영상 재생');
    final hasSound = value.volume > 0;
    return Row(
      children: [
        IconButton(
          // 준비되기 전에는 초점을 받지 못해서, 누를 수 있게 된 때 받는다.
          autofocus: onPlay != null,
          onPressed: onPlay,
          icon: Icon(playIcon),
          tooltip: playLabel,
        ),
        Expanded(
          child: Slider(
            value: now,
            max: max(total, 1),
            onChanged: onSeek == null
                ? null
                : (to) => onSeek!(Duration(milliseconds: to.round())),
            semanticFormatterCallback: (to) =>
                '${(to / 1000).round()}초, 전체 ${(total / 1000).round()}초',
          ),
        ),
        Text(
          '${_clock(value.position)} / ${_clock(value.duration)}',
          style: const TextStyle(
            fontSize: 14,
            fontFeatures: [FontFeature.tabularFigures()],
          ),
        ),
        IconButton(
          onPressed: onSound,
          icon: Icon(
            hasSound ? Icons.volume_up_rounded : Icons.volume_off_rounded,
          ),
          tooltip: hasSound ? '소리 끄기' : '소리 켜기',
        ),
      ],
    );
  }

  static String _clock(Duration time) =>
      '${time.inMinutes}:${(time.inSeconds % 60).toString().padLeft(2, '0')}';
}

class _Failed extends StatelessWidget {
  const _Failed({required this.onRetry});

  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: Wrap(
      spacing: 12,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        const KoText('영상을 틀지 못했어요.', style: dialogText),
        OutlinedButton(onPressed: onRetry, child: const Text('다시 불러오기')),
      ],
    ),
  );
}
