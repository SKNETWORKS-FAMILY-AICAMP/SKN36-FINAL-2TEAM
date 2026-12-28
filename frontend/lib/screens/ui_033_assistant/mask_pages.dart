import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/contract.dart';
import '../../widgets/card_frame.dart';

/// 계약서 두 쪽에서 가린 자리와 덜 가린 자리를 보여 주는 작은 그림.
/// 같은 내용을 글로도 적으므로 화면 낭독기는 읽지 않는다.
class MaskPages extends StatelessWidget {
  const MaskPages({super.key, required this.mask});
  final MaskCheck mask;

  static const _width = 128.0;
  static const _height = _width * 1.414;

  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Wrap(
        spacing: 16,
        runSpacing: 10,
        children: [
          for (final page in [1, 2])
            Column(
              children: [
                _page(page),
                const SizedBox(height: 4),
                Text('$page쪽', style: smallMuted),
              ],
            ),
        ],
      ),
    ),
  );

  Widget _page(int page) => Container(
    width: _width,
    height: _height,
    decoration: BoxDecoration(
      color: AppColors.paper,
      border: Border.all(color: AppColors.rule),
      borderRadius: BorderRadius.circular(4),
    ),
    child: Stack(
      children: [
        for (var y = 14.0; y < _height - 10; y += 9)
          Positioned(
            left: 11,
            right: 11,
            top: y,
            height: 2,
            child: const ColoredBox(color: AppColors.track),
          ),
        for (final spot in mask.covered)
          if (spot.page == page)
            _place(
              spot,
              height: _height * .07,
              child: const ColoredBox(color: AppColors.ink),
            ),
        for (final (index, spot) in mask.found.indexed)
          if (spot.page == page)
            _place(
              spot,
              height: 18,
              child: DecoratedBox(
                decoration: BoxDecoration(
                  color: AppColors.statusWait,
                  border: Border.all(color: AppColors.warning, width: 2),
                  borderRadius: BorderRadius.circular(2),
                ),
                child: Center(
                  child: Text(
                    '${index + 1}',
                    style: const TextStyle(
                      fontSize: 11,
                      height: 1,
                      fontWeight: FontWeight.w800,
                      color: AppColors.statusWaitText,
                    ),
                  ),
                ),
              ),
            ),
      ],
    ),
  );

  Widget _place(
    MaskSpot spot, {
    required double height,
    required Widget child,
  }) => Positioned(
    left: spot.x * _width,
    top: spot.y * _height - 2,
    width: spot.width * _width,
    height: height,
    child: child,
  );
}
