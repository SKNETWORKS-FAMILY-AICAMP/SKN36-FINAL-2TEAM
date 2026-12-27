import 'package:flutter/painting.dart';

/// 랜딩의 낮과 밤 모습. 그림과 그 위의 글자·버튼 색을 함께 정한다.
/// 지금은 새해 그림만 있다. 평소와 크리스마스 그림은 아직 만들지 않았다.
enum LandingLook {
  day,
  night;

  /// 해가 지는 저녁 6시 무렵부터 동트는 아침 6시 반 무렵까지 밤으로 본다.
  static LandingLook at(DateTime time) {
    final minutes = time.hour * 60 + time.minute;
    return minutes >= 18 * 60 + 6 || minutes < 6 * 60 + 36 ? night : day;
  }

  bool get isNight => this == night;

  String get hero => 'assets/images/landing_$name.webp';

  /// 첫 화면에서 차례로 트는 영상. 밤에는 인사와 보름달이 번갈아 나온다.
  List<String> get films => [
    'assets/videos/landing_$name.mp4',
    if (isNight) 'assets/videos/landing_night_moon.mp4',
  ];

  String get find => 'assets/images/find_$name.webp';
  String get help => 'assets/images/help_$name.webp';

  /// 두 그림의 바깥쪽 끝에 있는 하늘과 땅. 넓은 화면에서 옆으로 늘여 쓴다.
  String get findEdge => 'assets/images/find_edge_$name.webp';
  String get helpEdge => 'assets/images/help_edge_$name.webp';

  /// 두 그림의 맨 윗줄. 높은 화면에서 위로 늘여 초롱 줄을 잇는다.
  String get findTop => 'assets/images/find_top_$name.webp';
  String get helpTop => 'assets/images/help_top_$name.webp';

  /// 그림이 닿지 않는 곳에 이어지는 하늘.
  List<Color> get sky => isNight
      ? const [Color(0xFF02113E), Color(0xFF07266B)]
      : const [Color(0xFFC4E0F9), Color(0xFFDDEBF9), Color(0xFFF5ECE6)];

  /// 두 그림의 맨 위 하늘색. 그림보다 화면이 높을 때 그대로 이어진다.
  Color get findSky =>
      isNight ? const Color(0xFF011243) : const Color(0xFFB8D4FD);
  Color get helpSky =>
      isNight ? const Color(0xFF000F41) : const Color(0xFFFBE1DA);

  Color get title =>
      isNight ? const Color(0xFFFFF9EC) : const Color(0xFF0F2A1D);
  Color get body => isNight ? const Color(0xFFDDE5F2) : const Color(0xFF2E4135);
  Color get kicker =>
      isNight ? const Color(0xFFB9E3B4) : const Color(0xFF125C35);
  Color get link => isNight ? const Color(0xFFE3EAF8) : const Color(0xFF2B4B39);

  Color get button =>
      isNight ? const Color(0xFF1C2C50) : const Color(0xFFFFFEFA);
  Color get buttonText =>
      isNight ? const Color(0xFFFFF9EC) : const Color(0xFF103D28);
  Color get buttonLine =>
      isNight ? const Color(0xFF8497BF) : const Color(0xFF9DBBA3);

  Color get noteBackground =>
      isNight ? const Color(0xFF22489F) : const Color(0xFFCDD9FB);
  Color get noteText =>
      isNight ? const Color(0xFFF1F5FF) : const Color(0xFF34465C);

  Color get snow => isNight ? const Color(0xFFEAF0FF) : const Color(0xFFFFFFFF);

  /// 손으로 그은 듯한 강조선.
  Color get stroke => const Color(0xFFF6A81C);
}
