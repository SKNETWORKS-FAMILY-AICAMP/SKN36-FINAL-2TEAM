import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../app/app_scope.dart';
import '../app/router.dart';
import '../app/theme.dart';
import '../screens/ui_004_mypage/notice_preview.dart';
import 'brand.dart';
import 'sign_in.dart';

class _Menu {
  const _Menu(this.path, this.label, this.icon);
  final String path;
  final String label;
  final IconData icon;
}

const _menus = [
  _Menu(AppRoutes.home, '홈', Icons.home_outlined),
  _Menu(AppRoutes.recommend, '추천 챗봇', Icons.chat_bubble_outline),
  _Menu(AppRoutes.assistant, '도우미 챗봇', Icons.description_outlined),
  _Menu(AppRoutes.mypage, '마이페이지', Icons.person_outline),
];

/// 모든 화면이 함께 쓰는 틀. 넓으면 위쪽 메뉴, 좁으면 아래쪽 메뉴를 보여 준다.
class AppShell extends StatelessWidget {
  const AppShell({super.key, required this.location, required this.child});

  final String location;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final isMobile = MediaQuery.sizeOf(context).width < Breakpoints.mobile;
    return Scaffold(
      body: SafeArea(
        bottom: !isMobile,
        child: Column(
          children: [
            _Header(location: location, isMobile: isMobile),
            const Divider(),
            Expanded(child: child),
          ],
        ),
      ),
      bottomNavigationBar: isMobile ? _BottomMenu(location: location) : null,
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({required this.location, required this.isMobile});
  final String location;
  final bool isMobile;

  @override
  Widget build(BuildContext context) {
    // 랜딩에서는 두 챗봇 버튼이 잘 보이도록 위쪽 메뉴를 숨긴다(목업 v7).
    final showMenu = !isMobile && location != AppRoutes.home;
    final width = MediaQuery.sizeOf(context).width;
    final compact = width < Breakpoints.compactHeader;
    return Material(
      color: AppColors.paper,
      child: SizedBox(
        height: isMobile ? 60 : 75,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: isMobile ? 14 : (compact ? 24 : 44),
          ),
          child: Row(
            children: [
              InkWell(
                onTap: () => context.go(AppRoutes.home),
                borderRadius: BorderRadius.circular(8),
                child: Semantics(
                  label: '본가탈출 홈',
                  button: true,
                  excludeSemantics: true,
                  child: BrandLogo(compact: isMobile || compact),
                ),
              ),
              Expanded(
                child: showMenu
                    ? Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          for (final menu in _menus.take(3))
                            _HeaderMenu(
                              menu: menu,
                              selected: menu.path == location,
                              compact: compact,
                            ),
                        ],
                      )
                    : const SizedBox.shrink(),
              ),
              if (!isMobile)
                TextButton.icon(
                  onPressed: () => context.go(AppRoutes.mypage),
                  icon: const Icon(Icons.person_outline, size: 21),
                  label: const Text('마이페이지'),
                  style: TextButton.styleFrom(
                    foregroundColor: AppColors.ink,
                    textStyle: TextStyle(
                      fontFamily: 'Pretendard',
                      fontSize: compact ? 14 : 16,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
              const NoticeBell(),
              SizedBox(width: isMobile ? 4 : 12),
              _AccountButton(isMobile: isMobile),
            ],
          ),
        ),
      ),
    );
  }
}

/// 로그인 전에는 로그인 버튼, 뒤에는 누구로 로그인했는지 보여 준다.
class _AccountButton extends StatelessWidget {
  const _AccountButton({required this.isMobile});
  final bool isMobile;

  @override
  Widget build(BuildContext context) {
    final auth = AppScope.of(context).auth;
    return ListenableBuilder(
      listenable: auth,
      builder: (context, _) => OutlinedButton(
        onPressed: () => auth.isMember
            ? context.go(AppRoutes.mypage)
            : ensureMember(context),
        style: OutlinedButton.styleFrom(
          shape: const StadiumBorder(),
          padding: EdgeInsets.symmetric(horizontal: isMobile ? 13 : 19),
          side: const BorderSide(color: AppColors.green),
          foregroundColor: AppColors.deepGreen,
          textStyle: TextStyle(
            fontFamily: 'Pretendard',
            fontSize: isMobile ? 13 : 16,
            fontWeight: FontWeight.w700,
          ),
        ),
        child: Text(auth.member?.nickname ?? '로그인'),
      ),
    );
  }
}

class _HeaderMenu extends StatelessWidget {
  const _HeaderMenu({
    required this.menu,
    required this.selected,
    required this.compact,
  });
  final _Menu menu;
  final bool selected;
  final bool compact;

  @override
  Widget build(BuildContext context) => Semantics(
    selected: selected,
    button: true,
    child: InkWell(
      onTap: () => context.go(menu.path),
      child: Container(
        margin: EdgeInsets.symmetric(horizontal: compact ? 9 : 26),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          border: Border(
            top: const BorderSide(color: Colors.transparent, width: 3),
            bottom: BorderSide(
              color: selected ? AppColors.green : Colors.transparent,
              width: 3,
            ),
          ),
        ),
        child: Text(
          menu.label,
          style: TextStyle(
            fontSize: compact ? 15 : 18,
            fontWeight: FontWeight.w700,
            color: selected ? AppColors.deepGreen : AppColors.ink,
          ),
        ),
      ),
    ),
  );
}

class _BottomMenu extends StatelessWidget {
  const _BottomMenu({required this.location});
  final String location;

  @override
  Widget build(BuildContext context) => Material(
    // 선택한 메뉴의 배경(Ink)이 가려지지 않게 색을 Material에 준다.
    color: AppColors.paper,
    shape: const Border(top: BorderSide(color: AppColors.line)),
    child: SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        child: Row(
          children: [
            for (final menu in _menus)
              Expanded(
                child: Semantics(
                  selected: menu.path == location,
                  button: true,
                  child: InkWell(
                    onTap: () => context.go(menu.path),
                    borderRadius: BorderRadius.circular(12),
                    child: Ink(
                      padding: const EdgeInsets.symmetric(vertical: 6),
                      decoration: BoxDecoration(
                        color: menu.path == location ? AppColors.soft : null,
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(menu.icon, size: 22, color: AppColors.ink),
                          const SizedBox(height: 3),
                          Text(
                            menu.label,
                            style: const TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              color: AppColors.ink,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    ),
  );
}
