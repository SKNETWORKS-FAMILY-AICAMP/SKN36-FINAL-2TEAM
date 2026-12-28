import 'package:material_ui/material_ui.dart';

import 'input_fields.dart';

/// 년, 월, 일을 하나씩 고르는 칸.
class DateField extends StatefulWidget {
  const DateField({
    super.key,
    required this.label,
    required this.value,
    required this.onChanged,
    this.helper,
  });
  final String label;
  final DateTime? value;

  /// 셋을 모두 골라야 알린다.
  final ValueChanged<DateTime> onChanged;
  final String? helper;

  @override
  State<DateField> createState() => _DateFieldState();
}

class _DateFieldState extends State<DateField> {
  late int? _year = widget.value?.year;
  late int? _month = widget.value?.month;
  late int? _day = widget.value?.day;

  @override
  void didUpdateWidget(DateField old) {
    super.didUpdateWidget(old);
    if (widget.value case final value? when value != old.value) {
      _year = value.year;
      _month = value.month;
      _day = value.day;
    }
  }

  /// 고른 달의 마지막 날. 아직 고르지 않았으면 31일까지 보여 준다.
  int get _lastDay => _year == null || _month == null
      ? 31
      : DateTime(_year!, _month! + 1, 0).day;

  void _change(VoidCallback change) {
    setState(() {
      change();
      if (_day case final day? when day > _lastDay) _day = _lastDay;
    });
    if ((_year, _month, _day) case (final year?, final month?, final day?)) {
      widget.onChanged(DateTime(year, month, day));
    }
  }

  @override
  Widget build(BuildContext context) {
    final thisYear = DateTime.now().year;
    final years = {
      for (var year = thisYear - 3; year <= thisYear + 6; year++) year,
      ?_year,
    }.toList()..sort();
    return LabeledField(
      label: widget.label,
      helper: widget.helper,
      child: Row(
        children: [
          Expanded(
            flex: 5,
            child: _part('년', _year, years, (value) => _year = value),
          ),
          const SizedBox(width: 6),
          Expanded(
            flex: 4,
            child: _part('월', _month, [
              for (var month = 1; month <= 12; month++) month,
            ], (value) => _month = value),
          ),
          const SizedBox(width: 6),
          Expanded(
            flex: 4,
            child: _part('일', _day, [
              for (var day = 1; day <= _lastDay; day++) day,
            ], (value) => _day = value),
          ),
        ],
      ),
    );
  }

  Widget _part(
    String unit,
    int? value,
    List<int> options,
    ValueChanged<int?> set,
  ) => Semantics(
    label: '${widget.label} $unit',
    child: DropdownButtonFormField<int>(
      key: ValueKey('$value-${options.length}'),
      initialValue: value,
      isExpanded: true,
      menuMaxHeight: 320,
      hint: Text(unit),
      decoration: const InputDecoration(
        contentPadding: EdgeInsets.symmetric(horizontal: 9, vertical: 14),
      ),
      items: [
        for (final option in options)
          DropdownMenuItem(
            value: option,
            child: FittedBox(
              fit: BoxFit.scaleDown,
              child: Text('$option$unit'),
            ),
          ),
      ],
      onChanged: (value) => _change(() => set(value)),
    ),
  );
}
