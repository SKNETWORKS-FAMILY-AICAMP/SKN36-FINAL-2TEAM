import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/recommendation.dart';
import '../../data/repositories.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import 'chat_texts.dart';
import 'condition_fields.dart';
import 'recommend_chat_controller.dart';

/// 챗봇 대신 직접 적는 카드. AI가 답하지 못할 때도 끝까지 진행할 수 있다.
class ManualCard extends StatefulWidget {
  const ManualCard({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  State<ManualCard> createState() => _ManualCardState();
}

class _ManualCardState extends State<ManualCard> {
  final _form = GlobalKey<FormState>();
  late final List<ChatQuestion> _questions = widget.chat.manualQuestions;
  late final List<AnswerKey> _keys = [for (final q in _questions) ...q.keys];
  late final Map<AnswerKey, Object?> _values = {
    for (final key in _keys) key: _current(key),
  };
  late List<ScoreKind> _priorities = [
    ...widget.chat.answers.effectivePriorities,
  ];

  Object? _current(AnswerKey key) {
    final answers = widget.chat.answers;
    if (key.finance case final financeKey?) return answers.finance[financeKey];
    if (key.condition case final conditionKey?) {
      return answers.field(conditionKey).value;
    }
    return answers.size;
  }

  void _movePriority(int index, int delta) {
    final next = index + delta;
    if (next < 0 || next >= _priorities.length) return;
    setState(() {
      final list = [..._priorities];
      final item = list.removeAt(index);
      list.insert(next, item);
      _priorities = list;
    });
  }

  void _submit() {
    if (!_form.currentState!.validate()) return;
    widget.chat.submitManual(
      _values,
      priorities: _questions.contains(ChatQuestion.priority)
          ? _priorities
          : null,
    );
  }

  @override
  Widget build(BuildContext context) {
    final chat = widget.chat;
    final first = _questions.first;
    return CardFrame(
      label: '대화를 계속할 수 있어요',
      title: '직접 입력하기',
      children: [
        const KoText('AI가 답하지 못해도 괜찮아요. 알고 계신 내용만 적어 주세요.'),
        const SizedBox(height: 12),
        KoText(
          _questions.map(plainQuestion).join(' '),
          style: const TextStyle(
            fontWeight: FontWeight.w700,
            color: AppColors.ink,
          ),
        ),
        const SizedBox(height: 14),
        Form(
          key: _form,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              for (final (index, key) in _keys.indexed) ...[
                if (index > 0) const SizedBox(height: 12),
                _field(key),
              ],
              if (_questions.contains(ChatQuestion.priority))
                for (final (index, kind) in _priorities.indexed)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      alignment: WrapAlignment.spaceBetween,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          '${index + 1}순위 · ${kind.label} (${priorityRankWeights[index]})',
                          style: const TextStyle(fontWeight: FontWeight.w700),
                        ),
                        Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            OutlinedButton(
                              onPressed: index > 0
                                  ? () => _movePriority(index, -1)
                                  : null,
                              child: const Text('위로'),
                            ),
                            const SizedBox(width: 6),
                            OutlinedButton(
                              onPressed: index < _priorities.length - 1
                                  ? () => _movePriority(index, 1)
                                  : null,
                              child: const Text('아래로'),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
            ],
          ),
        ),
        const SizedBox(height: 16),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton(
              onPressed: chat.busy ? null : _submit,
              child: const Text('이 내용으로 계속하기'),
            ),
            OutlinedButton(
              onPressed: chat.busy ? null : chat.skipQuestion,
              child: Text(
                chat.isAskingAgain
                    ? '그대로 두기'
                    : requiredLater(first.keys.firstOrNull) == null
                    ? '모르는 항목은 건너뛰기'
                    : '나중에 적기',
              ),
            ),
            if (chat.canGoBack)
              OutlinedButton(
                onPressed: chat.busy ? null : chat.goToPreviousQuestion,
                child: const Text('이전 질문'),
              ),
          ],
        ),
      ],
    );
  }

  Widget _field(AnswerKey key) {
    void change(Object? value) => setState(() => _values[key] = value);
    if (key.finance case final financeKey?) {
      return NumberField.money(
        label: financeKey.label,
        hint: financeKey.hint,
        won: _values[key] as int?,
        onChanged: change,
      );
    }
    if (key.condition case final conditionKey?) {
      return conditionInput(
        conditionKey,
        value: _values[key],
        onChanged: change,
      );
    }
    final size = _values[key] as SizeRange?;
    final pyeong = size?.min == null
        ? null
        : size!.min! / squareMetersPerPyeong;
    return NumberField(
      label: '가장 작은 크기',
      unit: '평',
      hint: '예: 6',
      helper: '비워 두면 크기를 가리지 않아요.',
      text: pyeong == null ? '' : _oneDecimal(pyeong),
      parse: double.tryParse,
      onChanged: (num? value) => change(
        value == null
            ? SizeRange.any
            : SizeRange(
                min: double.parse(_oneDecimal(value * squareMetersPerPyeong)),
              ),
      ),
    );
  }

  static String _oneDecimal(num value) =>
      value.toStringAsFixed(1).replaceFirst(RegExp(r'\.0$'), '');
}
