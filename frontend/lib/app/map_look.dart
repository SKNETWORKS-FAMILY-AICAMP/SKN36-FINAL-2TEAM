import 'package:material_ui/material_ui.dart';

/// 통근시간으로 나눈 동의 종류.
enum MapKind { top, inside, overNear, overFar, unknown }

/// 지도에만 쓰는 색. 목업의 지도와 같다.
abstract final class MapLook {
  static const ground = Color(0xFFFBF9F1);
  static const land = Color(0xFFF5F1E4);
  static const seam = Color(0xFFFFFEFA);
  static const top = Color(0xFF8CC4A1);
  static const topLine = Color(0xFF047857);
  static const goal = Color(0xFFC6D3E4);
  static const pin = Color(0xFF2C4A78);
  static const green = Color(0x337FA873);
  static const water = Color(0xFFBCD8DB);
  static const waterText = Color(0xFF5F8F98);
  static const veil = Color(0x9EFBF9F1);
  static const border = Color(0xD993A98F);
  static const rail = Color(0x8C9AA79A);
  static const otherRoute = Color(0xFF8D988D);
  static const late = Color(0xFFA44C16);
  static const text = Color(0xFF2E4335);
  static const stationLine = Color(0xFF45604B);

  static Color of(MapKind? kind) => switch (kind) {
    MapKind.top => top,
    MapKind.inside => const Color(0xFFCFE3C2),
    MapKind.overNear => const Color(0xFFF4DDAE),
    MapKind.overFar => const Color(0xFFE6B08A),
    MapKind.unknown => const Color(0xFFD3D3C9),
    null => land,
  };

  /// 지하철 노선이 정한 색. 버스는 한 가지 색으로 보여 준다.
  static Color line(String name, {required bool isRail}) => !isRail
      ? const Color(0xFF4A6A8C)
      : switch (name) {
          '1호선' => const Color(0xFF0052A4),
          '2호선' => const Color(0xFF00A84D),
          '3호선' => const Color(0xFFEF7C1C),
          '4호선' => const Color(0xFF00A5DE),
          '5호선' => const Color(0xFF996CAC),
          '6호선' => const Color(0xFFCD7C2F),
          '7호선' => const Color(0xFF747F00),
          '8호선' => const Color(0xFFE6186C),
          '9호선' => const Color(0xFFA8996F),
          '경의중앙선' => const Color(0xFF5FAF8E),
          '수인분당선' => const Color(0xFFF2B705),
          '공항철도' => const Color(0xFF0090D2),
          '신분당선' => const Color(0xFFD4003B),
          '우이신설선' => const Color(0xFF9FAD33),
          '신림선' => const Color(0xFF6789CA),
          '경춘선' => const Color(0xFF0C8E72),
          '서해선' => const Color(0xFF81A914),
          _ => topLine,
        };

  /// 노란 수인분당선 위에서는 흰 글자가 보이지 않는다.
  static Color onLine(String name) =>
      name == '수인분당선' ? const Color(0xFF3B2C00) : Colors.white;
}
