import 'package:material_ui/material_ui.dart';

import '../app/app_scope.dart';
import '../app/theme.dart';
import '../data/models/conditions.dart';
import 'formatters.dart';
import 'ko_text.dart';
import 'card_frame.dart';
import 'private_input.dart';

/// 카드에 놓는 입력 칸. 칸마다 값이 바뀌면 바로 알리고,
/// 잘못 적은 값은 알리지 않고 칸 아래에 이유를 보여 준다.

/// 이름, 칸, 도움말을 세로로 놓는다.
class LabeledField extends StatelessWidget {
  const LabeledField({
    super.key,
    required this.label,
    required this.child,
    this.helper,
    this.fromAi = false,
  });

  final String label;
  final Widget child;
  final String? helper;

  /// 대화에서 알아들었지만 아직 사용자가 확인하지 않은 값인지.
  final bool fromAi;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Wrap(
        spacing: 8,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          KoText(
            label,
            style: const TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              color: AppColors.ink,
            ),
          ),
          if (fromAi) const StatusTag('AI가 채운 값', waiting: true),
        ],
      ),
      const SizedBox(height: 7),
      child,
      if (helper case final text?) ...[
        const SizedBox(height: 5),
        KoText(text, style: smallMuted),
      ],
    ],
  );
}

/// '확인함', '확인 필요'처럼 상태를 알리는 작은 표.
class StatusTag extends StatelessWidget {
  const StatusTag(this.text, {super.key, required this.waiting});
  final String text;
  final bool waiting;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color: waiting ? AppColors.statusWait : AppColors.soft,
      borderRadius: BorderRadius.circular(6),
    ),
    child: Padding(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w700,
          color: waiting ? AppColors.statusWaitText : AppColors.deepGreen,
        ),
      ),
    ),
  );
}

/// 넓으면 두 칸씩, 좁으면 한 칸씩 놓는다.
class FieldGrid extends StatelessWidget {
  const FieldGrid({super.key, required this.children});
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final width = constraints.maxWidth >= 460
          ? (constraints.maxWidth - 16) / 2
          : constraints.maxWidth;
      return Wrap(
        spacing: 16,
        runSpacing: 18,
        children: [
          for (final child in children) SizedBox(width: width, child: child),
        ],
      );
    },
  );
}

/// 숫자 칸. 빈칸은 null이고 0과 다르다.
class NumberField extends StatefulWidget {
  const NumberField({
    super.key,
    required this.label,
    required this.unit,
    required this.text,
    required this.parse,
    required this.onChanged,
    this.hint,
    this.helper,
    this.fromAi = false,
    this.onStep,
    this.emptyError,
  });

  /// 만 원으로 적고 원으로 받는 칸. [stepWon]이 있으면 − + 단추를 함께 둔다.
  NumberField.money({
    super.key,
    required this.label,
    required int? won,
    required ValueChanged<int?> this.onChanged,
    this.hint,
    this.helper,
    this.fromAi = false,
    int? stepWon,
    this.emptyError,
  }) : unit = '만 원',
       text = won == null ? '' : manwonText(won),
       parse = parseManwon,
       onStep = stepWon == null
           ? null
           : ((up) => onChanged(_nextStep(won ?? 0, stepWon, up: up)));

  final String label;
  final String unit;

  /// 지금 값을 칸에 넣을 글자. 밖에서 바뀌면 칸도 바뀐다.
  final String text;
  final num? Function(String text) parse;
  final Function onChanged;
  final String? hint;
  final String? helper;
  final bool fromAi;
  final ValueChanged<bool>? onStep;

  /// 꼭 받아야 하는 칸을 비웠을 때 보여 줄 말. 없으면 비워도 된다.
  final String? emptyError;

  /// 55에서 +를 누르면 60, −를 누르면 50처럼 단위에 맞춰 움직인다.
  static int _nextStep(int won, int step, {required bool up}) {
    final next = up
        ? won ~/ step * step + step
        : (won / step).ceil() * step - step;
    return next.clamp(0, 100000000000);
  }

  @override
  State<NumberField> createState() => _NumberFieldState();
}

class _NumberFieldState extends State<NumberField> {
  late final _input = TextEditingController(text: widget.text);
  final _focus = FocusNode();

  @override
  void initState() {
    super.initState();
    _focus.addListener(_tidyOnLeave);
  }

  @override
  void didUpdateWidget(NumberField old) {
    super.didUpdateWidget(old);
    // 적는 중에는 '1,0'처럼 중간에 쉼표가 끼지 않게 그대로 둔다.
    final sameValue = widget.parse(_input.text) == widget.parse(widget.text);
    if (widget.text != old.text && !(_focus.hasFocus && sameValue)) {
      _show(widget.text);
    }
  }

  /// 그리는 도중에 칸을 바꾸면 Form이 다시 그려져 오류가 나므로 다음 차례로 미룬다.
  void _show(String text) => WidgetsBinding.instance.addPostFrameCallback((_) {
    if (mounted) _input.text = text;
  });

  void _tidyOnLeave() {
    if (!_focus.hasFocus && widget.parse(_input.text) != null) {
      _input.text = widget.text;
    }
  }

  @override
  void dispose() {
    _input.dispose();
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LabeledField(
    label: widget.label,
    helper: widget.helper,
    fromAi: widget.fromAi,
    child: TextFormField(
      controller: _input,
      focusNode: _focus,
      keyboardType: const TextInputType.numberWithOptions(decimal: true),
      autovalidateMode: AutovalidateMode.onUserInteraction,
      validator: (text) => text!.trim().isEmpty
          ? widget.emptyError
          : widget.parse(text) == null
          ? '0 이상의 숫자로 적어 주세요.'
          : null,
      onChanged: (text) {
        final value = widget.parse(text);
        if (text.trim().isEmpty || value != null) widget.onChanged(value);
      },
      decoration: InputDecoration(
        hintText: widget.hint,
        suffixText: widget.unit,
        suffixIcon: widget.onStep == null
            ? null
            : Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  IconButton(
                    onPressed: () => widget.onStep!(false),
                    icon: const Icon(Icons.remove, size: 19),
                    tooltip: '${widget.label} 줄이기',
                  ),
                  IconButton(
                    onPressed: () => widget.onStep!(true),
                    icon: const Icon(Icons.add, size: 19),
                    tooltip: '${widget.label} 늘리기',
                  ),
                ],
              ),
      ),
    ),
  );
}

/// 여러 개를 누를 수 있는 칩.
class ChoiceChips extends StatelessWidget {
  const ChoiceChips({
    super.key,
    required this.options,
    required this.selected,
    required this.onChanged,
    this.labels = const {},
    this.unavailable = const {},
  });

  final List<String> options;
  final List<String> selected;
  final ValueChanged<List<String>> onChanged;
  final Map<String, String> labels;

  /// 자료가 없어 새로 고를 수 없는 것. 이미 고른 것은 뺄 수 있다.
  final Set<String> unavailable;

  @override
  Widget build(BuildContext context) => Wrap(
    spacing: 8,
    runSpacing: 8,
    children: [
      for (final option in options)
        FilterChip(
          label: Text(labels[option] ?? option),
          selected: selected.contains(option),
          onSelected: unavailable.contains(option) && !selected.contains(option)
              ? null
              : (on) => onChanged([
                  for (final name in options)
                    if (name == option ? on : selected.contains(name)) name,
                  // 다른 묶음에서 고른 것은 그대로 둔다.
                  for (final name in selected)
                    if (!options.contains(name)) name,
                ]),
        ),
    ],
  );
}

/// 접어 두고 필요할 때 펼치는 칸.
class Foldout extends StatelessWidget {
  const Foldout({
    super.key,
    required this.title,
    required this.children,
    this.note,
    this.controller,
    this.initiallyOpen = false,
  });

  final String title;
  final String? note;
  final List<Widget> children;
  final ExpansibleController? controller;
  final bool initiallyOpen;

  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      border: Border.all(color: AppColors.rule),
      borderRadius: BorderRadius.circular(12),
    ),
    child: Material(
      type: MaterialType.transparency,
      child: ExpansionTile(
        controller: controller,
        initiallyExpanded: initiallyOpen,
        maintainState: true,
        shape: const Border(),
        collapsedShape: const Border(),
        tilePadding: const EdgeInsets.symmetric(horizontal: 14),
        childrenPadding: const EdgeInsets.fromLTRB(14, 4, 14, 16),
        expandedCrossAxisAlignment: CrossAxisAlignment.stretch,
        title: KoText(
          title,
          style: const TextStyle(
            fontSize: 15,
            fontWeight: FontWeight.w700,
            color: AppColors.ink,
          ),
        ),
        subtitle: note == null ? null : KoText(note!, style: smallMuted),
        children: children,
      ),
    ),
  );
}

/// 출근하는 곳. 자유 문장을 풀이하지 않고 찾은 목록에서 고른 곳만 쓴다.
class PlaceField extends StatefulWidget {
  const PlaceField({
    super.key,
    required this.value,
    required this.onChanged,
    this.fromAi = false,
  });

  final String? value;
  final ValueChanged<String?> onChanged;
  final bool fromAi;

  @override
  State<PlaceField> createState() => _PlaceFieldState();
}

class _PlaceFieldState extends State<PlaceField> {
  late final _input = TextEditingController(text: widget.value ?? '');
  final _focus = FocusNode();
  bool _notFound = false;

  @override
  void initState() {
    super.initState();
    _focus.addListener(_matchOnLeave);
  }

  @override
  void didUpdateWidget(PlaceField old) {
    super.didUpdateWidget(old);
    if (widget.value != old.value && !_focus.hasFocus) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _input.text = widget.value ?? '';
      });
    }
  }

  Future<List<Place>> _search(String text) async {
    final places = await AppScope.of(context).repositories.places.search(text);
    if (mounted) setState(() => _notFound = places.isEmpty);
    return places;
  }

  /// 목록에서 고르지 않고 '강남'처럼 역 이름만 적고 나가도 알아듣는다.
  Future<void> _matchOnLeave() async {
    final text = _input.text.replaceAll(' ', '');
    if (_focus.hasFocus || text.isEmpty || text == widget.value) return;
    for (final place in await _search(text)) {
      final name = place.name.replaceAll(' ', '');
      if (mounted && (name == text || name == '$text역')) {
        _input.text = place.name;
        return widget.onChanged(place.name);
      }
    }
  }

  @override
  void dispose() {
    _input.dispose();
    _focus.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LabeledField(
    label: ConditionKey.destination.label,
    fromAi: widget.fromAi,
    helper: _notFound
        ? '찾는 곳이 없어요. 가까운 지하철역 이름으로 찾아 주세요.'
        : '이름을 적고 아래 목록에서 골라 주세요.',
    child: LayoutBuilder(
      builder: (context, constraints) => RawAutocomplete<Place>(
        textEditingController: _input,
        focusNode: _focus,
        displayStringForOption: (place) => place.name,
        optionsBuilder: (value) => _search(value.text),
        onSelected: (place) => widget.onChanged(place.name),
        fieldViewBuilder: (context, input, focus, onSubmitted) => TextFormField(
          controller: input,
          focusNode: focus,
          maxLength: 80,
          onFieldSubmitted: (_) => onSubmitted(),
          onChanged: (text) {
            if (text.trim().isEmpty) widget.onChanged(null);
          },
          validator: (text) => looksPrivate(text!)
              ? '자세한 주소나 개인정보 대신 역이나 건물 이름을 적어 주세요.'
              : text.isNotEmpty && text != widget.value
              ? '출근하는 곳은 목록에서 골라 주세요.'
              : null,
          decoration: const InputDecoration(
            hintText: '역이나 건물 이름으로 찾기',
            counterText: '',
            suffixIcon: Icon(Icons.search),
          ),
        ),
        optionsViewBuilder: (context, onSelected, places) => Align(
          alignment: Alignment.topLeft,
          child: Material(
            elevation: 5,
            color: AppColors.paper,
            borderRadius: BorderRadius.circular(10),
            clipBehavior: Clip.antiAlias,
            child: ConstrainedBox(
              constraints: BoxConstraints(
                maxWidth: constraints.maxWidth,
                maxHeight: 300,
              ),
              child: ListView.builder(
                padding: EdgeInsets.zero,
                shrinkWrap: true,
                itemCount: places.length,
                itemBuilder: (context, index) {
                  final place = places.elementAt(index);
                  final focused =
                      AutocompleteHighlightedOption.of(context) == index;
                  return ListTile(
                    title: Text(place.name),
                    subtitle: Text(place.note, style: smallMuted),
                    selected: focused,
                    selectedTileColor: AppColors.soft,
                    onTap: () => onSelected(place),
                  );
                },
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

/// 희망 통근시간. 45분처럼 대화에서 말한 값은 바꾸지 않고 목록에 함께 넣는다.
class CommuteField extends StatelessWidget {
  const CommuteField({
    super.key,
    required this.value,
    required this.onChanged,
    this.fromAi = false,
  });

  final int? value;
  final ValueChanged<int?> onChanged;
  final bool fromAi;

  String _label(int minutes) => switch (minutes) {
    _ when !commuteOptions.contains(minutes) => '$minutes분 이내 (말씀하신 시간)',
    60 => '60분 이내 (1시간)',
    90 => '90분 이내 (1시간 30분)',
    120 => '120분 이내 (2시간)',
    _ => '$minutes분 이내',
  };

  @override
  Widget build(BuildContext context) => LabeledField(
    label: ConditionKey.commute.label,
    fromAi: fromAi,
    child: SelectField<int?>(
      value: value,
      options: {
        null: '골라 주세요',
        for (final minutes in {...commuteOptions, ?value}.toList()..sort())
          minutes: _label(minutes),
      },
      onChanged: onChanged,
    ),
  );
}

class SelectField<T> extends StatelessWidget {
  const SelectField({
    super.key,
    required this.value,
    required this.options,
    required this.onChanged,
  });

  final T value;
  final Map<T, String> options;
  final ValueChanged<T?> onChanged;

  @override
  Widget build(BuildContext context) => DropdownButtonFormField<T>(
    // 밖에서 값이 바뀌면 새로 그린다. initialValue는 처음 한 번만 쓰이기 때문이다.
    key: ValueKey(value),
    initialValue: value,
    isExpanded: true,
    items: [
      for (final MapEntry(key: option, value: label) in options.entries)
        DropdownMenuItem(
          value: option,
          child: Text(label, overflow: TextOverflow.ellipsis),
        ),
    ],
    onChanged: onChanged,
  );
}
