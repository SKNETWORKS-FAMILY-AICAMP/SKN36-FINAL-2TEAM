import 'package:flutter/painting.dart';

import '../data/models/life_type.dart';

/// 목업 v8.40의 960px 원본 그림 기준 캐릭터 얼굴 중심과 폭(--x, --y, --w).
typedef LifeFaceCrop = ({double x, double y, double w});

/// 생활유형마다 다른 배경색, 글자색, 그림, 캐릭터 확대 위치.
extension LifeTypeLook on LifeType {
  String get image => 'assets/images/life_$name.webp';

  Color get tint => switch (this) {
    LifeType.growth => const Color(0xFFF6EFDC),
    LifeType.health => const Color(0xFFE3F1E6),
    LifeType.convenience => const Color(0xFFF4EADF),
    LifeType.leisure => const Color(0xFFF9E8ED),
    LifeType.food => const Color(0xFFFCEADD),
    LifeType.pet => const Color(0xFFECEAF7),
    LifeType.vehicle => const Color(0xFFE2EFF6),
    LifeType.balanced => const Color(0xFFE1F1EE),
    LifeType.home => const Color(0xFFEBF1DD),
    LifeType.rest => const Color(0xFFF5EFDB),
  };

  Color get inkColor => switch (this) {
    LifeType.growth => const Color(0xFF7A5310),
    LifeType.health => const Color(0xFF1E6B41),
    LifeType.convenience => const Color(0xFF7D4A23),
    LifeType.leisure => const Color(0xFF9A3B57),
    LifeType.food => const Color(0xFFA4431A),
    LifeType.pet => const Color(0xFF574B93),
    LifeType.vehicle => const Color(0xFF1F5F80),
    LifeType.balanced => const Color(0xFF17665B),
    LifeType.home => const Color(0xFF4F6420),
    LifeType.rest => const Color(0xFF6E5A1C),
  };

  LifeFaceCrop get faceCrop => switch (this) {
    LifeType.convenience => (x: 480, y: 222, w: 396),
    LifeType.food => (x: 486, y: 191, w: 334),
    LifeType.pet => (x: 470, y: 240, w: 390),
    LifeType.home => (x: 453, y: 204, w: 355),
    LifeType.rest => (x: 480, y: 185, w: 342),
    LifeType.growth => (x: 487, y: 212, w: 374),
    LifeType.health => (x: 462, y: 206, w: 356),
    LifeType.leisure => (x: 482, y: 234, w: 348),
    LifeType.vehicle => (x: 487, y: 171, w: 310),
    LifeType.balanced => (x: 489, y: 221, w: 412),
  };

  /// 한지가 맡은 유형. 나머지 다섯은 단지가 맡는다.
  bool get isHanji => const [
    LifeType.growth,
    LifeType.health,
    LifeType.leisure,
    LifeType.vehicle,
    LifeType.balanced,
  ].contains(this);
}

/// 목업 v8.40의 5칸 × 2줄 배치 순서(단지 다섯 → 한지 다섯).
const lifeTypeGalleryOrder = [
  LifeType.convenience,
  LifeType.food,
  LifeType.pet,
  LifeType.home,
  LifeType.rest,
  LifeType.growth,
  LifeType.health,
  LifeType.leisure,
  LifeType.vehicle,
  LifeType.balanced,
];
