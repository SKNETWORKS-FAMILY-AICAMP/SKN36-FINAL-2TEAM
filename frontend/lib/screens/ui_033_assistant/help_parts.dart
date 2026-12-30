import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/legal.dart';
import '../../data/models/policy.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';

const privateNotice = '개인정보는 남기지 않았어요. 주민번호·계좌번호·연락처·자세한 주소는 빼 주세요.';

const helpHeading = TextStyle(
  fontSize: 16.5,
  height: 1.45,
  fontWeight: FontWeight.w800,
  color: AppColors.ink,
);
const helpText = TextStyle(fontSize: 15, height: 1.6);
const helpStrong = TextStyle(
  fontSize: 15,
  height: 1.55,
  fontWeight: FontWeight.w700,
  color: AppColors.ink,
);

/// 카드 안의 작은 제목.
class HelpHeading extends StatelessWidget {
  const HelpHeading(this.text, {super.key});
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 18, bottom: 6),
    child: Semantics(header: true, child: KoText(text, style: helpHeading)),
  );
}

/// 이름과 설명이 있는 큰 버튼. 시작할 일, 동네, 정책을 고를 때 쓴다.
class PickTile extends StatelessWidget {
  const PickTile({
    super.key,
    required this.title,
    required this.onTap,
    this.note,
    this.selected,
    this.compact = false,
  });
  final String title;
  final String? note;
  final VoidCallback onTap;

  /// 고르는 목록이 아니면 null이다.
  final bool? selected;
  final bool compact;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: Material(
      color: selected ?? false ? AppColors.soft : AppColors.paper,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(4),
        side: BorderSide(
          color: selected ?? false ? AppColors.green : AppColors.rule,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: compact ? 11 : 14,
            vertical: compact ? 9 : 12,
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              KoText(title, style: helpStrong),
              if (note case final note?) KoText(note, style: smallMuted),
            ],
          ),
        ),
      ),
    ),
  );
}

/// 가로선과 오른쪽 화살표로 나눈 한 줄짜리 선택 목록.
class LinePickList extends StatelessWidget {
  const LinePickList({super.key, required this.children});
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: const BoxDecoration(
      border: Border(top: BorderSide(color: AppColors.line)),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: children,
    ),
  );
}

class LinePickTile extends StatelessWidget {
  const LinePickTile({
    super.key,
    required this.title,
    required this.onTap,
    this.note,
  });
  final String title;
  final String? note;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    child: Material(
      color: Colors.transparent,
      shape: const Border(bottom: BorderSide(color: AppColors.line)),
      child: InkWell(
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 54),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 12),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      KoText(title, style: helpStrong),
                      if (note case final note?)
                        Padding(
                          padding: const EdgeInsets.only(top: 2),
                          child: KoText(note, style: smallMuted),
                        ),
                    ],
                  ),
                ),
                const SizedBox(width: 10),
                const Icon(
                  Icons.chevron_right,
                  size: 22,
                  color: AppColors.deepGreen,
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}

/// 넓으면 두 칸, 좁으면 한 칸으로 놓는다.
class TwoColumns extends StatelessWidget {
  const TwoColumns({super.key, required this.children, this.from = 460});
  final List<Widget> children;
  final double from;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final width = constraints.maxWidth >= from
          ? (constraints.maxWidth - 12) / 2
          : constraints.maxWidth;
      return Wrap(
        spacing: 12,
        runSpacing: 10,
        children: [
          for (final child in children) SizedBox(width: width, child: child),
        ],
      );
    },
  );
}

/// 점이나 번호가 붙은 목록.
class HelpList extends StatelessWidget {
  const HelpList(this.items, {super.key, this.numbered = false});
  final List<String> items;
  final bool numbered;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      for (final (index, item) in items.indexed)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(
                width: 20,
                child: Text(
                  numbered ? '${index + 1}.' : '·',
                  style: helpText.copyWith(color: AppColors.green),
                ),
              ),
              Expanded(child: KoText(item, style: helpText)),
            ],
          ),
        ),
    ],
  );
}

/// 눈에 띄어야 하는 안내.
class HelpAlert extends StatelessWidget {
  const HelpAlert({super.key, required this.title, required this.children});
  final String title;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: AppColors.statusWait,
      borderRadius: BorderRadius.circular(12),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        KoText(title, style: helpStrong),
        const SizedBox(height: 4),
        ...children,
      ],
    ),
  );
}

/// 옅은 바탕의 묶음.
class HelpBox extends StatelessWidget {
  const HelpBox({super.key, required this.children});
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: AppColors.notice,
      borderRadius: BorderRadius.circular(12),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: children,
    ),
  );
}

/// 이름과 확인란 한 줄.
class CheckLine extends StatelessWidget {
  const CheckLine({
    super.key,
    required this.label,
    required this.value,
    required this.onChanged,
    this.note,
  });
  final String label;
  final String? note;
  final bool value;
  final ValueChanged<bool> onChanged;

  @override
  Widget build(BuildContext context) => Material(
    type: MaterialType.transparency,
    child: CheckboxListTile(
      value: value,
      onChanged: (value) => onChanged(value!),
      title: KoText(label, style: helpStrong),
      subtitle: note == null ? null : KoText(note!, style: smallMuted),
      controlAffinity: ListTileControlAffinity.leading,
      contentPadding: EdgeInsets.zero,
      dense: true,
    ),
  );
}

/// 조건이 맞는지 알리는 작은 표. 색만으로 나누지 않고 글로도 적는다.
class VerdictTag extends StatelessWidget {
  const VerdictTag(this.text, this.verdict, {super.key});
  VerdictTag.of(this.verdict, {super.key}) : text = verdict.label;
  final String text;
  final Verdict verdict;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color: switch (verdict) {
        Verdict.yes => AppColors.soft,
        Verdict.unsure => AppColors.statusWait,
        Verdict.no => AppColors.track,
      },
      borderRadius: BorderRadius.circular(6),
    ),
    child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w700,
          color: switch (verdict) {
            Verdict.yes => AppColors.deepGreen,
            Verdict.unsure => AppColors.statusWaitText,
            Verdict.no => AppColors.text,
          },
        ),
      ),
    ),
  );
}

Future<void> copyAddress(BuildContext context, String url) async {
  var copied = true;
  try {
    await Clipboard.setData(ClipboardData(text: url));
  } on PlatformException {
    copied = false;
  }
  if (!context.mounted) return;
  showNotice(context, copied ? '공식 사이트 주소를 복사했어요.' : '주소를 직접 적어 주세요. $url');
}

/// 밖의 사이트를 바로 열지 않고 주소를 알려 준다.
Future<void> showSite(
  BuildContext context, {
  required String name,
  required String message,
  required String url,
}) => showAppDialog<void>(
  context,
  title: '$name 안내',
  children: [
    KoText(message, style: dialogText),
    const SizedBox(height: 10),
    SelectableText(url, style: helpStrong),
    const SizedBox(height: 10),
    const KoText('주소를 복사해 직접 열어 주세요.', style: smallMuted),
  ],
  actions: (dialog) => [
    FilledButton(
      onPressed: () => copyAddress(context, url),
      child: const Text('공식 사이트 주소 복사하기'),
    ),
  ],
);

/// 근거를 찾지 못했을 때 답 대신 보여 준다.
class NoGround extends StatelessWidget {
  const NoGround({super.key, required this.offices});
  final List<LegalOffice> offices;

  @override
  Widget build(BuildContext context) => HelpAlert(
    title: '근거 부족',
    children: [
      const KoText('근거를 찾지 못했어요. 대한법률구조공단 같은 전문 기관에 상담해 보세요.', style: helpText),
      if (offices.firstOrNull case final office?)
        TextButton(
          onPressed: () => showSite(
            context,
            name: office.name,
            message: '실제 법령과 상담 안내는 공식 사이트에서 확인해 주세요.',
            url: office.url,
          ),
          child: const Text('전문 기관 안내 보기'),
        ),
    ],
  );
}

/// 근거로 쓴 조문과 시행일, 원문 주소.
class GroundList extends StatelessWidget {
  const GroundList({super.key, required this.grounds, this.cases = const []});
  final List<LawGround> grounds;
  final List<(String, String)> cases;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      for (final ground in grounds) ...[
        const SizedBox(height: 8),
        KoText(ground.name, style: helpStrong),
        if (ground.url case final url?)
          Wrap(
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text('시행 ${ground.effectiveOn}', style: smallMuted),
              TextButton(
                onPressed: () => copyAddress(context, url),
                child: Text(
                  '원문 주소 복사',
                  semanticsLabel: '${ground.name} 원문 주소 복사',
                ),
              ),
            ],
          )
        else
          const Text('법무부·국토교통부 표준 양식', style: smallMuted),
      ],
      if (cases.isNotEmpty) ...[
        const HelpHeading('참고한 판례'),
        for (final (name, text) in cases) ...[
          KoText(name, style: helpStrong),
          KoText(text, style: helpText),
        ],
        const SizedBox(height: 6),
        const KoText(
          '판례는 찾기쉬운 생활법령정보에 실린 내용이에요. 내 상황과 사실이 다르면 결과도 달라질 수 있어요.',
          style: smallMuted,
        ),
      ],
    ],
  );
}
