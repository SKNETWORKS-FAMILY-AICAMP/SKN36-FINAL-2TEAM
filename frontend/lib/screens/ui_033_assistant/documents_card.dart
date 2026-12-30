import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/policy.dart';
import '../../widgets/a4_page.dart';
import '../../widgets/brand.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import 'assistant_controller.dart';
import 'help_parts.dart';
import 'policy_card.dart';
import 'policy_flow.dart';

/// 신청 서류 준비. 실제 공고에 있는 서류만 보여 주고 대신 제출하지 않는다.
class DocumentsCard extends StatelessWidget {
  const DocumentsCard({super.key, required this.assistant});
  final AssistantController assistant;

  PolicyFlow get flow => assistant.policy;

  @override
  Widget build(BuildContext context) {
    final policy = flow.selected;
    if (policy == null) return _pick();
    return CardFrame(
      label: '신청 서류 준비',
      title: policy.name,
      children: [
        KoText(policy.period, style: helpText),
        const HelpHeading('모두 내는 서류'),
        for (final (index, (name, tip)) in policy.papers.indexed)
          CheckLine(
            label: name,
            note: tip,
            value: flow.readyPapers.contains(index),
            onChanged: (ready) => flow.setPaperReady(index, ready),
          ),
        if (policy.paperTip case final tip?) ...[
          const SizedBox(height: 8),
          HelpBox(children: [KoText(tip, style: helpText)]),
        ],
        if (policy.extraPapers.isNotEmpty) ...[
          const HelpHeading('해당할 때만 내는 서류'),
          for (final (name, timing) in policy.extraPapers) _Line(timing, name),
        ],
        const HelpHeading('신청서에 적는 내용'),
        if (policy.form == null)
          KoText(
            '이 정책은 신청서 양식을 아직 확인하지 못했어요. ${policy.siteName}의 신청 화면에서 확인해 주세요.',
            style: helpText,
          )
        else ...[
          const KoText('실제 신청서의 칸이에요. 앞에서 답한 내용은 채워 두었어요.', style: helpText),
          for (final (label, value, isKnown) in assistant.formRows)
            _Line(label, value, isStrong: isKnown),
        ],
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            FilledButton(
              onPressed: () => _showPaper(context, policy),
              child: const Text('체크리스트 PDF 저장 · 출력'),
            ),
            TextButton(
              onPressed: () => showPolicySite(context, policy),
              child: const Text('공식 사이트 안내'),
            ),
            TextButton(
              onPressed: () => checkPolicy(context, assistant, policy),
              child: const Text('조건 다시 확인하기'),
            ),
            TextButton(
              onPressed: () => flow.select(null),
              child: const Text('다른 정책 고르기'),
            ),
          ],
        ),
        const SizedBox(height: 8),
        KoText(
          '서류 목록의 근거: ${policy.paperSource}. 공고마다 달라질 수 있어요. 신청은 직접 해 주세요.',
          style: smallMuted,
        ),
      ],
    );
  }

  Widget _pick() {
    final list = flow.list;
    return CardFrame(
      label: '신청 서류 준비',
      title: '어떤 정책의 서류를 준비할까요?',
      children: [
        const KoText('정책마다 내는 서류가 달라요. 먼저 정책을 골라 주세요.', style: helpText),
        const SizedBox(height: 12),
        if (flow.error case final error?) ...[
          KoText(error, style: warningText),
          const SizedBox(height: 8),
          FilledButton(onPressed: flow.load, child: const Text('다시 시도하기')),
        ] else if (list == null)
          const LinearProgressIndicator(semanticsLabel: '불러오는 중')
        else
          LinePickList(
            children: [
              for (final policy in [...list.possible, ...list.excluded])
                LinePickTile(
                  title: policy.name,
                  note:
                      '${policy.isOpen ? '상시 신청' : '2026년 모집 끝남'} · 서류 ${policy.papers.length}가지',
                  onTap: () => assistant.openPapers(policy.id),
                ),
            ],
          ),
      ],
    );
  }

  Future<void> _showPaper(BuildContext context, Policy policy) {
    final paper = _Checklist(
      policy: policy,
      ready: flow.readyPapers,
      form: assistant.formRows,
      checkedOn: flow.list?.checkedOn ?? '',
      today: formatDate(DateTime.now()),
    );
    return showA4Dialog(
      context,
      title: '신청 준비 체크리스트',
      page: paper,
      html: () => paper.html,
    );
  }
}

class _Line extends StatelessWidget {
  const _Line(this.name, this.text, {this.isStrong = false});
  final String name;
  final String text;
  final bool isStrong;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 5),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Expanded(flex: 2, child: KoText(name, style: smallMuted)),
        const SizedBox(width: 10),
        Expanded(
          flex: 3,
          child: KoText(text, style: isStrong ? helpStrong : helpText),
        ),
      ],
    ),
  );
}

/// 종이 한 장에 담는 체크리스트. 화면과 인쇄 문서가 같은 내용을 쓴다.
class _Checklist extends StatelessWidget {
  const _Checklist({
    required this.policy,
    required this.ready,
    required this.form,
    required this.checkedOn,
    required this.today,
  });
  final Policy policy;
  final Set<int> ready;
  final List<(String, String, bool)> form;
  final String checkedOn;
  final String today;

  static const _small = TextStyle(fontSize: 11, color: AppColors.muted);

  String get _source =>
      '서류 목록의 근거: ${policy.paperSource}. 공고마다 달라질 수 있으니 신청하기 전에 공식 공고를 다시 확인해 주세요. 신청은 직접 해 주세요.';

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Row(
        children: [
          const BrandLogo(compact: true),
          const Spacer(),
          Text('$today 작성\n정책을 확인한 날짜 $checkedOn', style: _small),
        ],
      ),
      const Divider(color: AppColors.green, height: 22, thickness: 2),
      const Text(
        '신청 준비 체크리스트',
        style: TextStyle(
          fontSize: 27,
          fontWeight: FontWeight.w800,
          color: AppColors.ink,
        ),
      ),
      KoText('${policy.name} · ${policy.support}', style: _body),
      const SizedBox(height: 8),
      KoText('신청하는 곳: ${policy.siteName} ${policy.siteUrl}', style: _body),
      KoText('신청 기간: ${policy.period}', style: _body),
      _heading('모두 내는 서류'),
      for (final (index, (name, tip)) in policy.papers.indexed)
        _check(name, tip, isOn: ready.contains(index)),
      if (policy.paperTip case final tip?) KoText(tip, style: _small),
      if (policy.extraPapers.isNotEmpty) _heading('해당할 때만 내는 서류'),
      for (final (name, timing) in policy.extraPapers) _check(name, timing),
      if (form.isNotEmpty) _heading('신청서에 적는 내용'),
      for (final (label, value, isKnown) in form)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 3),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(width: 230, child: KoText(label, style: _body)),
              Expanded(
                child: KoText(
                  value,
                  style: isKnown
                      ? _body.copyWith(fontWeight: FontWeight.w800)
                      : _small,
                ),
              ),
            ],
          ),
        ),
      const SizedBox(height: 14),
      const Divider(),
      const SizedBox(height: 8),
      KoText(_source, style: _small),
    ],
  );

  static const _body = TextStyle(fontSize: 13, height: 1.5);

  Widget _heading(String text) => Padding(
    padding: const EdgeInsets.only(top: 13, bottom: 4),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 14.5,
        fontWeight: FontWeight.w800,
        color: AppColors.deepGreen,
      ),
    ),
  );

  Widget _check(String name, String tip, {bool isOn = false}) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 4),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(
          isOn ? Icons.check_box : Icons.check_box_outline_blank,
          size: 18,
          color: AppColors.green,
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              KoText(name, style: _body.copyWith(fontWeight: FontWeight.w700)),
              KoText(tip, style: _small),
            ],
          ),
        ),
      ],
    ),
  );

  String get html {
    String line(String name, String tip, {bool isOn = false}) =>
        '<li><strong>${isOn ? '☑' : '☐'} ${escapeHtml(name)}</strong> <small>${escapeHtml(tip)}</small></li>';
    final body = StringBuffer()
      ..write('<p><small>$today 작성 · 정책을 확인한 날짜 $checkedOn</small></p>')
      ..write('<h1>신청 준비 체크리스트</h1>')
      ..write(
        '<p><strong>${escapeHtml(policy.name)}</strong> · ${escapeHtml(policy.support)}</p>',
      )
      ..write(
        '<p>신청하는 곳: ${escapeHtml(policy.siteName)} ${escapeHtml(policy.siteUrl)}</p>',
      )
      ..write('<p>신청 기간: ${escapeHtml(policy.period)}</p>')
      ..write('<h2>모두 내는 서류</h2><ul>');
    for (final (index, (name, tip)) in policy.papers.indexed) {
      body.write(line(name, tip, isOn: ready.contains(index)));
    }
    body.write('</ul>');
    if (policy.paperTip case final tip?) {
      body.write('<p><small>${escapeHtml(tip)}</small></p>');
    }
    if (policy.extraPapers.isNotEmpty) {
      body.write('<h2>해당할 때만 내는 서류</h2><ul>');
      for (final (name, timing) in policy.extraPapers) {
        body.write(line(name, timing));
      }
      body.write('</ul>');
    }
    if (form.isNotEmpty) {
      body.write('<h2>신청서에 적는 내용</h2><ul>');
      for (final (label, value, isKnown) in form) {
        final text = escapeHtml(value);
        body.write(
          '<li>${escapeHtml(label)}: ${isKnown ? '<strong>$text</strong>' : '<small>$text</small>'}</li>',
        );
      }
      body.write('</ul>');
    }
    body.write('<footer><p>${escapeHtml(_source)}</p></footer>');
    return a4Html(
      title: '본가탈출_신청준비_${policy.name.replaceAll(' ', '')}_$today',
      body: body.toString(),
    );
  }
}
