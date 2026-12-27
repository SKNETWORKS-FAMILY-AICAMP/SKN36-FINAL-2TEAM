import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/input_fields.dart';

/// 조건 하나의 입력 칸. 확인 카드와 직접 입력 카드가 함께 쓴다.
Widget conditionInput(
  ConditionKey key, {
  required Object? value,
  required ValueChanged<Object?> onChanged,
  bool fromAi = false,
}) {
  // 하나도 고르지 않으면 "비움"이다. "꼭 필요한 곳은 없어요"는 대화에서만 답할 수 있다.
  void changeNames(List<String> names) =>
      onChanged(names.isEmpty ? null : names);
  final names = value is List<String> ? value : const <String>[];
  return switch (key) {
    ConditionKey.destination => PlaceField(
      value: value as String?,
      onChanged: onChanged,
      fromAi: fromAi,
    ),
    ConditionKey.commute => CommuteField(
      value: value as int?,
      onChanged: onChanged,
      fromAi: fromAi,
    ),
    ConditionKey.deposit => NumberField.money(
      label: key.label,
      won: value as int?,
      onChanged: onChanged,
      stepWon: 500000,
      hint: '예: 1,000',
      helper: '직접 적거나 버튼으로 50만 원씩 바꿔요.',
      fromAi: fromAi,
    ),
    ConditionKey.rent => NumberField.money(
      label: key.label,
      won: value as int?,
      onChanged: onChanged,
      stepWon: 100000,
      hint: '예: 60',
      helper: '직접 적거나 버튼으로 10만 원씩 바꿔요.',
      fromAi: fromAi,
    ),
    ConditionKey.housing => LabeledField(
      label: key.label,
      fromAi: fromAi,
      helper: '여러 개 고를 수 있어요. 원룸은 오피스텔·빌라·단독·다가구를 함께 골라 주세요.',
      child: ChoiceChips(
        options: housingOptions,
        labels: housingLabels,
        selected: names,
        onChanged: changeNames,
      ),
    ),
    ConditionKey.facilities => LabeledField(
      label: key.label,
      fromAi: fromAi,
      child: _ChoicePicker(
        empty: '시설을 골라 주세요',
        groups: facilityGroups,
        labels: const {facilityWithoutData: '쇼핑 · 자료 준비 중'},
        unavailable: const {facilityWithoutData},
        selected: names,
        onChanged: changeNames,
      ),
    ),
    ConditionKey.area => LabeledField(
      label: key.label,
      fromAi: fromAi,
      helper: '점수는 그대로 두고, 고른 구 안의 순위를 먼저 보여 드려요.',
      child: _ChoicePicker(
        empty: '서울의 구를 골라 주세요',
        groups: const {'': seoulDistricts},
        selected: names,
        onChanged: changeNames,
      ),
    ),
    ConditionKey.age => LabeledField(
      label: key.label,
      fromAi: fromAi,
      child: SelectField<String?>(
        value: value as String?,
        options: {null: '선택하지 않음', for (final age in ageOptions) age: age},
        onChanged: onChanged,
      ),
    ),
  };
}

/// 고를 것이 많아 접어 두는 칸. 접힌 자리에 고른 것을 보여 준다.
class _ChoicePicker extends StatelessWidget {
  const _ChoicePicker({
    required this.empty,
    required this.groups,
    required this.selected,
    required this.onChanged,
    this.labels = const {},
    this.unavailable = const {},
  });

  final String empty;
  final Map<String, List<String>> groups;
  final List<String> selected;
  final ValueChanged<List<String>> onChanged;
  final Map<String, String> labels;
  final Set<String> unavailable;

  @override
  Widget build(BuildContext context) => Foldout(
    title: selected.isEmpty ? empty : selected.join(', '),
    children: [
      for (final MapEntry(key: group, value: names) in groups.entries) ...[
        if (group.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 10, bottom: 7),
            child: KoText(
              group,
              style: const TextStyle(fontSize: 13, color: AppColors.muted),
            ),
          ),
        ChoiceChips(
          options: names,
          labels: labels,
          unavailable: unavailable,
          selected: selected,
          onChanged: onChanged,
        ),
      ],
    ],
  );
}
