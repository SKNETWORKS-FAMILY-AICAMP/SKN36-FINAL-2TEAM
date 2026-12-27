import 'package:flutter/widgets.dart';

/// 붓글씨 로고(12-25 확정). 작은 자리에는 사람 그림을 뺀 것을 쓴다.
class BrandLogo extends StatelessWidget {
  const BrandLogo({super.key, this.compact = false});
  final bool compact;

  @override
  Widget build(BuildContext context) => Image.asset(
    compact ? 'assets/images/logo_small.webp' : 'assets/images/logo.webp',
    height: compact ? 40 : 56,
    excludeFromSemantics: true,
  );
}
