import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import 'recommend_chat_controller.dart';

/// 확인 카드의 비중 조절(UI-012). 숫자만 바꾸고 점수는 추천받을 때 계산한다.
class ReviewWeights extends StatelessWidget {
  const ReviewWeights({super.key, required this.chat, required this.lifeTune});
  final RecommendChatController chat;
  final ExpansibleController lifeTune;

  @override
  Widget build(BuildContext context) {
    final answers = chat.answers;
    final weights = answers.weights;
    final typeNote = _lifeTypeNote(answers);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _LastWeights(chat: chat),
        LabeledField(
          label: '가장 중요한 것',
          child: SelectField<String?>(
            value: answers.priority,
            options: {
              null: '아직 모르겠어요',
              for (final text in {...priorityOptions, ?answers.priority})
                text: text,
            },
            onChanged: chat.setPriority,
          ),
        ),
        const SizedBox(height: 10),
        KoText(_proposal, style: smallMuted),
        const SizedBox(height: 8),
        for (final kind in ScoreKind.values)
          Row(
            children: [
              SizedBox(
                width: 52,
                child: Text(
                  kind.label,
                  style: const TextStyle(fontWeight: FontWeight.w700),
                ),
              ),
              Expanded(
                child: Slider(
                  value: weights.of(kind).toDouble(),
                  max: 100,
                  divisions: 100,
                  label: '${weights.of(kind)}',
                  semanticFormatterCallback: (value) =>
                      '${kind.label} 비중 ${value.round()}',
                  onChanged: (value) => chat.setWeight(kind, value.round()),
                ),
              ),
              SizedBox(
                width: 34,
                child: Text(
                  '${weights.of(kind)}',
                  textAlign: TextAlign.end,
                  style: const TextStyle(
                    fontSize: 17,
                    fontWeight: FontWeight.w800,
                    color: AppColors.deepGreen,
                  ),
                ),
              ),
            ],
          ),
        KoText(
          '합계 ${weights.total} · 하나를 움직이면 나머지가 함께 바뀌어 합계는 항상 100이에요.',
          style: smallMuted,
        ),
        if (typeNote != null) ...[
          const SizedBox(height: 14),
          KoText(typeNote, style: const TextStyle(fontSize: 14, height: 1.55)),
        ],
        const SizedBox(height: 14),
        Foldout(
          controller: lifeTune,
          title: '생활 세부 조절 (선택)',
          note: lifeLevelNote(answers),
          children: [
            const KoText(
              '위에서 고른 ‘필요한 시설’과 내가 정한 생활유형에 맞춰 두었어요. 다르게 보고 싶은 것만 바꿔 주세요.',
              style: smallMuted,
            ),
            for (final MapEntry(key: group, value: names)
                in facilityGroups.entries)
              _LifeRow(chat: chat, group: group, facilities: names),
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: chat.resetLifeLevels,
                child: const Text('처음 맞춘 값으로 되돌리기'),
              ),
            ),
          ],
        ),
      ],
    );
  }

  String get _proposal {
    if (chat.usesLastWeights) return '가장 중요한 것을 다시 고르거나 아래에서 직접 바꿔도 돼요.';
    if (chat.answers.weights != chat.suggestion.weights) {
      return '직접 맞춘 비중이에요. 가장 중요한 것을 다시 고르면 자동으로 맞춰요.';
    }
    final label = chat.suggestion.label;
    return label == null
        ? '아직 고르지 않아서 기본 비중으로 두었어요. 고르면 비중이 자동으로 바뀌어요.'
        : '$label 비중을 높여서 맞췄어요. 아래에서 직접 바꿔도 돼요.';
  }

  String? _lifeTypeNote(Answers answers) {
    final groups = answers.typeGroupsInUse;
    if (groups.isEmpty) return null;
    final after = answers.weights.infrastructure == 0
        ? '지금은 생활 비중이 0이라 쓰이지 않아요.'
        : '아래에서 고칠 수 있어요.';
    return '생활유형 ${answers.lifeType!.label}에 맞춰 ${withObject(groups.join(', '))} ‘중요해요’로 맞춰 두었어요. $after';
  }
}

/// 생활 세부를 어떻게 보는지 한 줄로. 확인 카드와 결과가 함께 쓴다.
String lifeLevelNote(Answers answers) {
  if (answers.weights.infrastructure == 0) return '생활 비중이 0이라 지금은 쓰지 않아요.';
  final high = answers.groupsAt(LifeLevel.high);
  final off = answers.groupsAt(LifeLevel.off);
  final count = facilityGroups.length;
  if (off.length == count) return '모두 안 보기로 했어요. 하나 이상 골라 주세요.';
  return [
    if (high.length == count)
      '일곱 가지를 모두 똑같이 봐요.'
    else if (high.isNotEmpty)
      '${high.join(', ')} 쪽을 더 중요하게 봐요.'
    else if (off.isEmpty)
      '일곱 가지를 고르게 봐요.',
    if (off.isNotEmpty) '${off.join(', ')} 쪽은 빼고 봐요.',
  ].join(' ');
}

/// 회원이 지난번 추천에 쓴 비중.
class _LastWeights extends StatelessWidget {
  const _LastWeights({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final last = chat.lastWeights;
    if (!chat.isMember || last == null || chat.isEditing) {
      return const SizedBox.shrink();
    }
    final using = chat.usesLastWeights;
    final weights = last.weights;
    return Container(
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.fromLTRB(14, 8, 8, 8),
      decoration: BoxDecoration(
        color: AppColors.notice,
        borderRadius: BorderRadius.circular(11),
      ),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 8,
        children: [
          KoText(
            using
                ? '지난번에 쓴 비중으로 시작했어요. 이대로 추천받아도 돼요.'
                : '지난번에는 주거비 ${weights.housing} / 통근 ${weights.commute} / 생활 ${weights.infrastructure}으로 보셨어요.',
          ),
          TextButton(
            onPressed: using ? chat.dropLastWeights : chat.applyLastWeights,
            child: Text(using ? '새로 맞추기' : '지난번 비중 쓰기'),
          ),
        ],
      ),
    );
  }
}

class _LifeRow extends StatelessWidget {
  const _LifeRow({
    required this.chat,
    required this.group,
    required this.facilities,
  });
  final RecommendChatController chat;
  final String group;
  final List<String> facilities;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 16),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        KoText(
          group,
          style: const TextStyle(
            fontWeight: FontWeight.w700,
            color: AppColors.ink,
          ),
        ),
        KoText(
          [
            for (final name in facilities)
              name == facilityWithoutData ? '$name(자료 준비 중)' : name,
          ].join(' · '),
          style: smallMuted,
        ),
        const SizedBox(height: 7),
        SegmentedButton<LifeLevel>(
          showSelectedIcon: false,
          segments: [
            for (final level in LifeLevel.values)
              ButtonSegment(value: level, label: Text(level.label)),
          ],
          selected: {chat.answers.lifeLevelOf(group)},
          onSelectionChanged: (levels) =>
              chat.setLifeLevel(group, levels.single),
        ),
      ],
    ),
  );
}
