import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/legal.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/ko_text.dart';
import 'assistant_controller.dart';
import 'help_parts.dart';

/// 법률 질문. 찾은 조문으로만 답하고, 근거가 없으면 상담할 곳을 알려 준다.
class LegalCard extends StatefulWidget {
  const LegalCard({super.key, required this.assistant, this.onShowSide});
  final AssistantController assistant;

  /// 옆 칸이 보이지 않는 좁은 화면에서만 받는다.
  final VoidCallback? onShowSide;

  @override
  State<LegalCard> createState() => _LegalCardState();
}

class _LegalCardState extends State<LegalCard> {
  late final _input = TextEditingController(text: widget.assistant.legalDraft);

  AssistantController get assistant => widget.assistant;

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  Future<void> _ask(String question) async {
    if (question.trim().isEmpty) return;
    final accepted = await assistant.askLegal(question);
    if (!mounted) return;
    accepted ? _input.clear() : showNotice(context, privateNotice);
  }

  @override
  Widget build(BuildContext context) {
    final answer = assistant.legalAnswer;
    final hasResult = answer != null || assistant.foundNothing;
    return CardFrame(
      label: '법률 질문 · 예시 답변',
      title: assistant.isAsking
          ? '법 조문을 찾고 있어요'
          : answer?.topic.question ??
                (assistant.foundNothing ? '답을 찾지 못했어요' : '어떤 점이 궁금하세요?'),
      children: [
        if (assistant.isAsking)
          const LinearProgressIndicator(semanticsLabel: '답을 찾는 중')
        else if (answer != null)
          _Answer(
            answer: answer,
            offices: assistant.legalOffices,
            onShowSide: widget.onShowSide,
          )
        else if (assistant.foundNothing)
          NoGround(offices: assistant.legalOffices)
        else
          const KoText(
            '자주 묻는 질문을 고르거나 직접 적어 주세요. 법 조문을 찾아 할 일과 함께 알려 드려요.',
            style: helpText,
          ),
        if (hasResult) const HelpHeading('다른 질문하기'),
        const SizedBox(height: 10),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final topic in assistant.legalTopics)
              ChoiceChip(
                label: Text(topic.label),
                selected: topic.label == answer?.topic.label,
                onSelected: (_) => _ask(topic.question),
              ),
            ActionChip(
              label: const Text('근거를 못 찾은 예시'),
              onPressed: () => _ask('신탁 등기가 된 집인데 계약해도 될까요?'),
            ),
          ],
        ),
        const SizedBox(height: 14),
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _input,
                maxLength: 250,
                onSubmitted: _ask,
                decoration: const InputDecoration(
                  hintText: '이름이나 주소 없이 질문해 주세요',
                  counterText: '',
                ),
              ),
            ),
            const SizedBox(width: 8),
            FilledButton(
              onPressed: assistant.isAsking ? null : () => _ask(_input.text),
              child: const Text('답변 보기'),
            ),
          ],
        ),
      ],
    );
  }
}

class _Answer extends StatelessWidget {
  const _Answer({
    required this.answer,
    required this.offices,
    required this.onShowSide,
  });
  final LegalAnswer answer;
  final List<LegalOffice> offices;
  final VoidCallback? onShowSide;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      KoText(
        answer.answer,
        style: helpText.copyWith(fontSize: 16, color: AppColors.ink),
      ),
      const SizedBox(height: 12),
      HelpBox(
        children: [
          const KoText('먼저 확인할 것', style: helpStrong),
          KoText(answer.checkFirst, style: helpText),
        ],
      ),
      const HelpHeading('근거'),
      for (final ground in answer.grounds)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              KoText(ground.name, style: helpStrong),
              if (ground.text case final text?) KoText(text, style: helpText),
            ],
          ),
        ),
      if (onShowSide case final onShowSide?)
        TextButton(onPressed: onShowSide, child: const Text('근거 자세히 보기')),
      TwoColumns(
        children: [
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const HelpHeading('해 볼 수 있는 일'),
              HelpList(answer.todo, numbered: true),
            ],
          ),
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [const HelpHeading('챙길 자료'), HelpList(answer.papers)],
          ),
        ],
      ),
      const HelpHeading('상담할 곳'),
      for (final office in offices)
        Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  KoText(office.name, style: helpStrong),
                  KoText(office.help, style: smallMuted),
                ],
              ),
            ),
            TextButton(
              onPressed: () => copyAddress(context, office.url),
              child: Text('주소 복사', semanticsLabel: '${office.name} 주소 복사'),
            ),
          ],
        ),
      const SizedBox(height: 8),
      const KoText(
        '공식 자료로 만든 예시이고 팀 검토 전이에요. 내 상황에 맞는 법률 판단은 상담을 받아 주세요.',
        style: smallMuted,
      ),
    ],
  );
}
