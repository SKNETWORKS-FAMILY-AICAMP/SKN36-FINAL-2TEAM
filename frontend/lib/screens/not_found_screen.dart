import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../app/router.dart';
import '../widgets/simple_page.dart';

class NotFoundScreen extends StatelessWidget {
  const NotFoundScreen({super.key});

  @override
  Widget build(BuildContext context) => SimplePage(
    image: 'assets/images/danji_map.webp',
    title: '찾는 화면이 없어요',
    message: '주소가 바뀌었거나 잘못 적혔을 수 있어요.',
    actions: [
      FilledButton(
        onPressed: () => context.go(AppRoutes.home),
        child: const Text('홈으로 가기'),
      ),
    ],
  );
}
