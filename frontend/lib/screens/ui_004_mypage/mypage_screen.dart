import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/answers.dart';
import '../../widgets/sign_in.dart';
import '../../widgets/simple_page.dart';
import 'analysis_target.dart';
import 'alerts_page.dart';
import 'mypage_rail.dart';
import 'profile_page.dart';
import 'region_analysis.dart';

/// UI-004 마이페이지. 회원만 본다.
class MypageScreen extends StatelessWidget {
  const MypageScreen({super.key, required this.tab, this.admCode});
  final MypageTab tab;
  final String? admCode;

  @override
  Widget build(BuildContext context) {
    final auth = AppScope.of(context).auth;
    return ListenableBuilder(
      listenable: auth,
      builder: (context, _) => auth.isMember
          ? _MemberPage(tab: tab, admCode: admCode)
          : SimplePage(
              image: 'assets/images/danji_map.webp',
              title: '마이페이지는 회원만 볼 수 있어요',
              message: '추천받은 동네의 자세한 분석, 비교 보고서, 월세·재계약·정책 알림이 여기에 모여요.',
              actions: [
                FilledButton(
                  onPressed: () =>
                      ensureMember(context, const MemberOnly.mypage()),
                  child: const Text('로그인하고 보기'),
                ),
              ],
            ),
    );
  }
}

class _MemberPage extends StatefulWidget {
  const _MemberPage({required this.tab, required this.admCode});
  final MypageTab tab;
  final String? admCode;

  @override
  State<_MemberPage> createState() => _MemberPageState();
}

class _MemberPageState extends State<_MemberPage> {
  final _scroll = ScrollController();
  List<ExampleRecommendation> _examples = const [];
  String? _pickedId;
  bool _recentOpen = true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_examples.isEmpty) _loadExamples();
  }

  @override
  void didUpdateWidget(_MemberPage old) {
    super.didUpdateWidget(old);
    // 추천 카드에서 새 동네를 고르고 오면 가장 최근 추천을 보여 준다.
    if (widget.admCode != null && old.admCode != widget.admCode) {
      _pickedId = null;
    }
    if (old.tab != widget.tab) _toTop();
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  Future<void> _loadExamples() async {
    final examples = await AppScope.of(context).repositories.records.examples();
    if (mounted) setState(() => _examples = examples);
  }

  void _toTop() {
    if (_scroll.hasClients) _scroll.jumpTo(0);
  }

  void _pick(String id) {
    setState(() => _pickedId = id);
    if (widget.tab != MypageTab.analysis) {
      context.go(AppRoutes.mypage);
    } else {
      _toTop();
    }
  }

  AnalysisTarget? _target(List<PastRecommendation> recents) {
    if (recents.isNotEmpty) {
      return AnalysisTarget.mine(
        recents.firstWhere(
          (item) => item.id == _pickedId,
          orElse: () => recents.first,
        ),
      );
    }
    if (_examples.isEmpty) return null;
    return AnalysisTarget.example(
      _examples.firstWhere(
        (example) => example.item.id == _pickedId,
        orElse: () => _examples.first,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final scope = AppScope.of(context);
    final width = MediaQuery.sizeOf(context).width;
    return ListenableBuilder(
      listenable: Listenable.merge([scope.recommendChat, scope.notices]),
      builder: (context, _) {
        final target = _target(scope.recommendChat.recentsInOrder);
        final isSide = width >= Breakpoints.compactHeader;
        final rail = MypageRail(
          tab: widget.tab,
          chat: scope.recommendChat,
          examples: _examples,
          selectedId: target?.id,
          unread: scope.notices.unread,
          onPick: _pick,
          isSide: isSide,
          recentOpen: _recentOpen,
          onToggleRecent: () => setState(() => _recentOpen = !_recentOpen),
        );
        final page = Padding(
          padding: width < Breakpoints.mobile
              ? const EdgeInsets.fromLTRB(16, 16, 16, 40)
              : const EdgeInsets.fromLTRB(26, 14, 26, 48),
          child: switch (widget.tab) {
            MypageTab.analysis when target == null => const Center(
              child: Text('추천을 불러오고 있어요'),
            ),
            MypageTab.analysis => RegionAnalysis(
              target: target!,
              admCode: widget.admCode,
            ),
            MypageTab.alerts => const AlertsPage(),
            MypageTab.profile => const ProfilePage(),
          },
        );
        if (!isSide) {
          return SingleChildScrollView(
            controller: _scroll,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [rail, page],
            ),
          );
        }
        return Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            rail,
            Expanded(
              child: SingleChildScrollView(controller: _scroll, child: page),
            ),
          ],
        );
      },
    );
  }
}
