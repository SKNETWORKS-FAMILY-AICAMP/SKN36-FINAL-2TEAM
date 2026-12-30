import 'package:material_ui/material_ui.dart';

import '../app/app_scope.dart';
import '../app/theme.dart';
import '../data/models/conditions.dart';
import '../data/models/finance.dart';
import '../data/models/member.dart';
import '../data/repositories.dart';
import '../screens/ui_041_chat/chat_texts.dart';
import 'app_dialog.dart';
import 'formatters.dart';
import 'ko_text.dart';

/// 회원만 쓸 수 있는 화면 앞에서 보여 주는 말.
class MemberOnly {
  const MemberOnly.mypage()
    : title = '마이페이지는 회원만 볼 수 있어요',
      message = '회원가입하면 이런 내용을 볼 수 있어요.',
      benefits = const [
        '추천받은 동네의 자세한 분석',
        '동네를 한 장에 모은 비교 보고서',
        '월세 납입·재계약·정책 마감 알림과 일정',
      ],
      note = null;

  const MemberOnly.region(String name)
    : title = '동네 상세는 회원만 볼 수 있어요',
      message = '회원가입하면 $name의 이런 내용을 볼 수 있어요.',
      benefits = const [
        '주거비·통근·생활 항목별 점수',
        '보증금·월세가 어느 금액대에 많은지',
        '집 위치에 따라 달라지는 통근시간',
        '생활시설 분류별 점수',
      ],
      note = '지금 보던 추천 결과는 그대로 있어요. 가입하면 바로 이어서 볼 수 있어요.';

  const MemberOnly.report()
    : title = '보고서는 가입한 뒤에 만들 수 있어요',
      message = '가입하면 같은 조건으로 다시 계산해 만들어 드려요.',
      benefits = const [],
      note = null;

  /// 정책 목록과 서류는 누구나 보고, 내 답과 견주는 것만 회원이 쓴다(12-28 결정).
  const MemberOnly.policyCheck(String name)
    : title = '해당하는지 확인하려면 로그인해 주세요',
      message = '로그인하면 $name의 조건을 바로 이어서 확인할 수 있어요.',
      benefits = const [
        '집 소유·혼인·소득 같은 조건을 하나씩 비교',
        '관심 정책을 모아 두고 다시 보기',
        '저장한 답은 다음 정책을 볼 때 다시 쓰기',
      ],
      note = '정책 목록과 신청 서류는 로그인하지 않아도 볼 수 있어요.';

  final String title;
  final String message;
  final List<String> benefits;
  final String? note;
}

/// 회원이면 바로, 아니면 로그인한 뒤에 true. 로그인하지 않으면 false다.
/// 로그인 방법은 카카오 하나이고, 처음 온 사람만 약관에 동의한다(12-25 결정).
Future<bool> ensureMember(BuildContext context, [MemberOnly? reason]) async {
  final scope = AppScope.of(context);
  if (scope.auth.isMember) return true;
  final asNewcomer = await _showKakao(context, reason);
  if (asNewcomer == null) return false;
  try {
    final visit = await scope.auth.visitKakao(asNewcomer: asNewcomer);
    if (visit == KakaoVisit.newcomer) {
      if (!context.mounted || !await _agreeToTerms(context)) return false;
      await scope.auth.completeSignUp();
    }
  } on DataException catch (error) {
    if (context.mounted) showNotice(context, error.message);
    return false;
  }
  if (!context.mounted) return false;
  final chat = scope.recommendChat;
  final keeps = chat.answers.hasAnyCondition && await _askToImport(context);
  await chat.onSignedIn(keepsConditions: keeps);
  return context.mounted;
}

/// 처음 가입하는지를 돌려준다. 닫으면 null이다.
Future<bool?> _showKakao(BuildContext context, MemberOnly? reason) =>
    showAppDialog<bool>(
      context,
      title: reason?.title ?? '로그인',
      maxWidth: 440,
      children: [
        if (reason != null) ...[
          KoText(reason.message, style: dialogText),
          for (final benefit in reason.benefits)
            Padding(
              padding: const EdgeInsets.only(top: 7),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Icon(Icons.check, size: 19, color: AppColors.green),
                  const SizedBox(width: 8),
                  Expanded(child: KoText(benefit)),
                ],
              ),
            ),
          if (reason.note case final note?)
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: KoText(note, style: _small),
            ),
          const SizedBox(height: 18),
        ],
        Builder(builder: (context) => _KakaoStart(signsUp: reason != null)),
      ],
    );

class _KakaoStart extends StatelessWidget {
  const _KakaoStart({required this.signsUp});

  /// 회원가입을 권하며 연 창인지. 체험 버튼의 순서만 달라진다.
  final bool signsUp;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      FilledButton.icon(
        onPressed: () => Navigator.pop(context, signsUp),
        icon: const Icon(Icons.chat_bubble, size: 19),
        label: const Text('카카오로 시작하기'),
        style: FilledButton.styleFrom(
          backgroundColor: AppColors.kakao,
          foregroundColor: AppColors.kakaoText,
        ),
      ),
      const SizedBox(height: 10),
      const KoText('처음이면 약관에 동의하고 가입해요. 가입한 적이 있으면 바로 로그인돼요.', style: _small),
      const SizedBox(height: 14),
      _DashedBox(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const KoText('화면 체험이라 실제 카카오 계정에는 연결하지 않아요.', style: _small),
            const SizedBox(height: 10),
            OutlinedButton(
              onPressed: () => Navigator.pop(context, !signsUp),
              style: OutlinedButton.styleFrom(backgroundColor: AppColors.paper),
              child: Text(signsUp ? '이미 가입한 회원으로 체험하기' : '처음 가입하는 화면 체험하기'),
            ),
          ],
        ),
      ),
    ],
  );
}

class _DashedBox extends StatelessWidget {
  const _DashedBox({required this.child});
  final Widget child;

  @override
  Widget build(BuildContext context) => CustomPaint(
    painter: const _DashedBorderPainter(),
    child: DecoratedBox(
      decoration: BoxDecoration(
        color: AppColors.side,
        borderRadius: BorderRadius.circular(4),
      ),
      child: Padding(padding: const EdgeInsets.all(12), child: child),
    ),
  );
}

class _DashedBorderPainter extends CustomPainter {
  const _DashedBorderPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = AppColors.buttonBorder
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2;
    final rrect = RRect.fromRectAndRadius(
      Offset.zero & size,
      const Radius.circular(4),
    );
    final path = Path()..addRRect(rrect);
    const dash = 5.0;
    const gap = 4.0;
    for (final metric in path.computeMetrics()) {
      var distance = 0.0;
      while (distance < metric.length) {
        final next = (distance + dash).clamp(0.0, metric.length);
        canvas.drawPath(metric.extractPath(distance, next), paint);
        distance += dash + gap;
      }
    }
  }

  @override
  bool shouldRepaint(covariant _DashedBorderPainter oldDelegate) => false;
}

Future<bool> _agreeToTerms(BuildContext context) async =>
    await showAppDialog<bool>(
      context,
      title: '약관에 동의해 주세요',
      maxWidth: 440,
      children: const [_TermsForm()],
    ) ??
    false;

class _TermsForm extends StatefulWidget {
  const _TermsForm();

  @override
  State<_TermsForm> createState() => _TermsFormState();
}

class _TermsFormState extends State<_TermsForm> {
  bool _terms = false;
  bool _privacy = false;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      const KoText('처음 오셨네요. 아래 내용에 동의하면 가입이 끝나요.', style: dialogText),
      CheckboxListTile(
        value: _terms,
        onChanged: (value) => setState(() => _terms = value!),
        title: const KoText('이용약관 동의 (필수, 체험용)'),
        controlAffinity: ListTileControlAffinity.leading,
        contentPadding: EdgeInsets.zero,
      ),
      CheckboxListTile(
        value: _privacy,
        onChanged: (value) => setState(() => _privacy = value!),
        title: const KoText('개인정보 처리 동의 (필수, 체험용)'),
        controlAffinity: ListTileControlAffinity.leading,
        contentPadding: EdgeInsets.zero,
      ),
      const SizedBox(height: 12),
      FilledButton(
        onPressed: _terms && _privacy
            ? () => Navigator.pop(context, true)
            : null,
        child: const Text('동의하고 가입 끝내기'),
      ),
      TextButton(
        onPressed: () => Navigator.pop(context, false),
        child: const Text('가입 취소하기'),
      ),
    ],
  );
}

Future<bool> _askToImport(BuildContext context) async {
  final answers = AppScope.of(context).recommendChat.answers;
  return await showAppDialog<bool>(
        context,
        title: '지금 조건과 예산을 옮길까요?',
        children: [
          const KoText(
            '로그인했어요. 아래 조건과 예산을 계정에 저장하면 다시 적지 않고 추천을 이어서 볼 수 있어요.',
            style: dialogText,
          ),
          const SizedBox(height: 10),
          for (final key in ConditionKey.values)
            if (answers.field(key).hasValue)
              ValueLine(key.label, describeCondition(key, answers)),
          for (final key in financeForAccount)
            if (answers.finance[key] case final won?)
              ValueLine(key.label, formatManwon(won)),
          const SizedBox(height: 10),
          const KoText(
            '대화 내용과 모은 돈·비상금은 옮기지 않아요. 필요하면 확인 카드에서 다시 적어 주세요.',
            style: _small,
          ),
        ],
        actions: (context) => [
          OutlinedButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('지금은 옮기지 않기'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('동의하고 옮기기'),
          ),
        ],
      ) ??
      false;
}

/// 창 안에서 왼쪽 이름과 오른쪽 값을 한 줄로 보여 준다.
class ValueLine extends StatelessWidget {
  const ValueLine(this.label, this.value, {super.key});
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 6),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(flex: 4, child: KoText(label, style: _small)),
        Expanded(
          flex: 6,
          child: KoText(
            value,
            textAlign: TextAlign.end,
            style: const TextStyle(
              fontWeight: FontWeight.w700,
              color: AppColors.ink,
            ),
          ),
        ),
      ],
    ),
  );
}

const _small = TextStyle(fontSize: 13, height: 1.55, color: AppColors.muted);
