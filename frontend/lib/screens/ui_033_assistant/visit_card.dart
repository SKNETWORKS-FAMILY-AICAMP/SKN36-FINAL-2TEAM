import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/recommendation.dart';
import '../../data/models/visit.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/date_field.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/private_input.dart';
import 'assistant_controller.dart';
import 'help_parts.dart';
import 'visit_flow.dart';

String visitDateText(VisitSheet sheet) => switch (sheet.date) {
  null => '방문일 미정',
  final date => '${date.month}월 ${date.day}일 방문',
};

/// 집 점검표. 대화를 접고 가운데 칸을 모두 쓴다.
/// 집이 좋은지 나쁜지는 판단하지 않고 표시한 것만 모아 보여 준다.
class VisitCard extends StatelessWidget {
  const VisitCard({super.key, required this.assistant});
  final AssistantController assistant;

  VisitFlow get flow => assistant.visit;

  @override
  Widget build(BuildContext context) {
    final sheet = flow.current;
    if (sheet != null) {
      return sheet.isDone
          ? _Summary(flow: flow, sheet: sheet)
          : _Sheet(key: ValueKey(sheet.id), flow: flow, sheet: sheet);
    }
    return flow.isMaking
        ? _NewSheet(flow: flow, regions: assistant.regions)
        : _SheetList(flow: flow);
  }
}

class _SheetList extends StatelessWidget {
  const _SheetList({required this.flow});
  final VisitFlow flow;

  Future<void> _delete(BuildContext context, VisitSheet sheet) async {
    final agreed = await confirmDialog(
      context,
      title: '점검표를 지울까요?',
      message: '${sheet.title}의 표시와 메모가 지워지고, 되돌릴 수 없어요.',
      confirm: '지우기',
      cancel: '그대로 두기',
    );
    if (!agreed) return;
    await flow.delete(sheet);
    if (context.mounted) showNotice(context, '점검표를 지웠어요.');
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const CardLabel('집 점검표'),
      const CardTitle('어느 집의 점검표를 볼까요?'),
      const SizedBox(height: 6),
      const KoText(
        '전에 쓴 점검표를 열어 못 본 것과 다시 볼 것을 이어서 고칠 수 있어요.',
        style: helpText,
      ),
      const SizedBox(height: 14),
      for (final sheet in flow.sheets)
        Padding(
          padding: const EdgeInsets.only(bottom: 10),
          child: Row(
            children: [
              Expanded(
                child: PickTile(
                  title: sheet.title,
                  note:
                      '${visitDateText(sheet)} · ${sheet.left.isEmpty ? '모두 확인함' : '다시 볼 것 ${sheet.left.length}개'}',
                  onTap: () => flow.open(sheet),
                ),
              ),
              const SizedBox(width: 6),
              TextButton(
                onPressed: () => _delete(context, sheet),
                child: Text('지우기', semanticsLabel: '${sheet.title} 점검표 지우기'),
              ),
            ],
          ),
        ),
      const SizedBox(height: 6),
      FilledButton(onPressed: flow.startNew, child: const Text('새 점검표 만들기')),
      const SizedBox(height: 10),
      KoText(
        flow.isMember()
            ? '표시할 때마다 저장해요.'
            : '로그인하면 저장해 두고 나중에 다시 볼 수 있어요. 지금은 새로고침하면 사라져요.',
        style: smallMuted,
      ),
    ],
  );
}

class _NewSheet extends StatefulWidget {
  const _NewSheet({required this.flow, required this.regions});
  final VisitFlow flow;
  final List<RecommendedRegion> regions;

  @override
  State<_NewSheet> createState() => _NewSheetState();
}

class _NewSheetState extends State<_NewSheet> {
  final _name = TextEditingController();

  /// 구 이름마다 그 구의 동 이름.
  Map<String, List<String>> _dongs = const {};
  String? _district;
  String? _dong;
  late DateTime _date = DateUtils.dateOnly(DateTime.now());

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_dongs.isEmpty) _loadDongs();
  }

  Future<void> _loadDongs() async {
    final map = await AppScope.of(context).repositories.map.seoul();
    if (!mounted) return;
    final found = <String, List<String>>{};
    for (final dong in map.dongs) {
      (found[dong.district] ??= []).add(dong.name);
    }
    setState(
      () => _dongs = {
        for (final district in found.keys.toList()..sort())
          district: found[district]!..sort(),
      },
    );
  }

  @override
  void dispose() {
    _name.dispose();
    super.dispose();
  }

  void _create() {
    final name = _name.text.trim();
    if (looksPrivatePaper(name)) return showNotice(context, privateNotice);
    widget.flow.create(
      district: _dong == null ? null : _district,
      dong: _dong,
      name: name,
      date: _date,
    );
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const CardLabel('집 점검표'),
      const CardTitle('어느 집을 보러 가세요?'),
      const SizedBox(height: 6),
      const KoText(
        '집마다 점검표를 한 장씩 만들어요. 아직 정하지 않았으면 비워 두어도 괜찮아요.',
        style: helpText,
      ),
      const SizedBox(height: 16),
      if (widget.regions.isNotEmpty) ...[
        const Text('내 추천 동네', style: helpStrong),
        const SizedBox(height: 7),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final region in widget.regions)
              ChoiceChip(
                label: Text('${region.name} (${region.district})'),
                selected: _dong == region.name && _district == region.district,
                onSelected: (_) => setState(() {
                  _district = region.district;
                  _dong = region.name;
                }),
              ),
          ],
        ),
        const SizedBox(height: 16),
      ],
      FieldGrid(
        children: [
          LabeledField(
            label: '구',
            child: SelectField<String?>(
              value: _dongs.containsKey(_district) ? _district : null,
              options: {
                null: '아직 안 정했어요',
                for (final district in _dongs.keys) district: district,
              },
              onChanged: (district) => setState(() {
                _district = district;
                _dong = null;
              }),
            ),
          ),
          LabeledField(
            label: '동',
            child: SelectField<String?>(
              value: (_dongs[_district] ?? const []).contains(_dong)
                  ? _dong
                  : null,
              options: {
                null: _district == null ? '구를 먼저 골라 주세요' : '아직 안 정했어요',
                for (final dong in _dongs[_district] ?? const <String>[])
                  dong: dong,
              },
              onChanged: (dong) => setState(() => _dong = dong),
            ),
          ),
          DateField(
            label: '방문하는 날',
            value: _date,
            onChanged: (date) => _date = date,
          ),
          LabeledField(
            label: '집을 구분할 이름',
            helper: '자세한 주소나 연락처는 적지 마세요.',
            child: TextField(
              controller: _name,
              maxLength: 20,
              decoration: const InputDecoration(
                hintText: '예: 역 근처 원룸',
                counterText: '',
              ),
            ),
          ),
        ],
      ),
      const SizedBox(height: 18),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          FilledButton(onPressed: _create, child: const Text('점검표 만들기')),
          if (widget.flow.sheets.isNotEmpty)
            TextButton(
              onPressed: widget.flow.openList,
              child: const Text('점검표 목록'),
            ),
        ],
      ),
    ],
  );
}

class _SheetHead extends StatelessWidget {
  const _SheetHead({
    required this.flow,
    required this.sheet,
    required this.title,
  });
  final VisitFlow flow;
  final VisitSheet sheet;
  final String title;

  @override
  Widget build(BuildContext context) => Row(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Expanded(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            CardTitle(title),
            KoText(
              '${visitDateText(sheet)} · ${flow.isMember() ? '표시할 때마다 저장해요' : '로그인하면 저장돼요'}',
              style: smallMuted,
            ),
          ],
        ),
      ),
      TextButton(onPressed: flow.openList, child: const Text('점검표 목록')),
    ],
  );
}

class _Sheet extends StatefulWidget {
  const _Sheet({super.key, required this.flow, required this.sheet});
  final VisitFlow flow;
  final VisitSheet sheet;

  @override
  State<_Sheet> createState() => _SheetState();
}

class _SheetState extends State<_Sheet> {
  late final _notes = TextEditingController(text: widget.sheet.notes);
  bool _hasPrivate = false;

  VisitFlow get flow => widget.flow;
  VisitSheet get sheet => widget.sheet;

  @override
  void dispose() {
    _notes.dispose();
    super.dispose();
  }

  void _write(String text) {
    final isPrivate = looksPrivatePaper(text);
    if (isPrivate != _hasPrivate) setState(() => _hasPrivate = isPrivate);
    if (!isPrivate) flow.write(text);
  }

  @override
  Widget build(BuildContext context) {
    final next = sheet.stage.next;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _SheetHead(flow: flow, sheet: sheet, title: sheet.title),
        const SizedBox(height: 14),
        Row(
          children: [
            for (final stage in VisitStage.values) Expanded(child: _tab(stage)),
          ],
        ),
        const SizedBox(height: 10),
        const KoText('위에서부터 하나씩 표시해요. 다시 누르면 풀려요.', style: smallMuted),
        const SizedBox(height: 4),
        _CheckTable(flow: flow, stage: sheet.stage),
        const SizedBox(height: 16),
        LabeledField(
          label: '다시 확인할 메모',
          child: TextField(
            controller: _notes,
            minLines: 2,
            maxLines: 5,
            maxLength: 500,
            onChanged: _write,
            decoration: InputDecoration(
              hintText: '다시 확인할 것 (주소·연락처는 빼 주세요)',
              errorText: _hasPrivate
                  ? '개인정보처럼 보여서 저장하지 않았어요. 번호나 주소를 빼 주세요.'
                  : null,
            ),
          ),
        ),
        const SizedBox(height: 10),
        FilledButton(
          onPressed: flow.next,
          child: Text(next == null ? '점검 마치기' : '${next.label} 점검하기'),
        ),
      ],
    );
  }

  Widget _tab(VisitStage stage) {
    final isOn = stage == sheet.stage;
    final marked = sheet.marks.keys.where((item) => item.stage == stage).length;
    return Semantics(
      button: true,
      selected: isOn,
      child: Material(
        color: isOn ? AppColors.soft : AppColors.side,
        child: InkWell(
          onTap: () => flow.goTo(stage),
          child: Container(
            padding: const EdgeInsets.symmetric(vertical: 13),
            decoration: BoxDecoration(
              border: Border(
                bottom: BorderSide(
                  color: isOn ? AppColors.green : AppColors.rule,
                  width: isOn ? 3 : 1,
                ),
              ),
            ),
            child: Text(
              '${stage.label} $marked/${stage.items.length}',
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 15,
                fontWeight: isOn ? FontWeight.w800 : FontWeight.w500,
                color: isOn ? AppColors.deepGreen : AppColors.text,
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// 고르는 이름은 맨 위에 한 번만 쓰고, 줄마다 빈 칸 세 개를 둔다.
/// 이름을 줄마다 쓰면 좁은 화면에서 길어져 한눈에 들어오지 않는다.
class _CheckTable extends StatelessWidget {
  const _CheckTable({required this.flow, required this.stage});
  final VisitFlow flow;
  final VisitStage stage;

  static double _columnWidth(VisitMark mark, {required bool isNarrow}) =>
      switch (mark) {
        VisitMark.again => isNarrow ? 60 : 104,
        VisitMark.checked || VisitMark.unknown => isNarrow ? 48 : 78,
      };

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final isNarrow = constraints.maxWidth < 480;
      final widths = {
        for (final mark in VisitMark.values)
          mark: _columnWidth(mark, isNarrow: isNarrow),
      };
      return Column(
        children: [
          _MarkNames(widths: widths),
          for (final item in VisitSheet.items)
            if (item.stage == stage)
              _CheckRow(flow: flow, item: item, widths: widths),
        ],
      );
    },
  );
}

class _MarkNames extends StatelessWidget {
  const _MarkNames({required this.widths});
  final Map<VisitMark, double> widths;

  // 칸마다 문항과 이름을 함께 읽어 주므로 이 줄은 읽지 않는다.
  @override
  Widget build(BuildContext context) => ExcludeSemantics(
    child: Container(
      padding: const EdgeInsets.only(top: 4, bottom: 6),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: AppColors.rule)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          const Spacer(),
          for (final MapEntry(key: mark, value: width) in widths.entries)
            SizedBox(
              width: width,
              child: KoText(
                mark.label,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  fontSize: 13,
                  height: 1.3,
                  fontWeight: FontWeight.w700,
                  color: AppColors.text,
                ),
              ),
            ),
        ],
      ),
    ),
  );
}

/// 한 줄에 확인란 세 개. 하나만 표시할 수 있고, 풀면 다시 고를 수 있다.
class _CheckRow extends StatelessWidget {
  const _CheckRow({
    required this.flow,
    required this.item,
    required this.widths,
  });
  final VisitFlow flow;
  final VisitItem item;
  final Map<VisitMark, double> widths;

  @override
  Widget build(BuildContext context) {
    final canMark = flow.canMark(item);
    final current = flow.current!.marks[item];
    return DecoratedBox(
      decoration: BoxDecoration(
        color: flow.nextItem == item ? AppColors.selectedCard : null,
        border: const Border(bottom: BorderSide(color: AppColors.line)),
      ),
      child: Row(
        children: [
          Expanded(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(8, 6, 8, 6),
              child: KoText(
                item.text,
                style: helpStrong.copyWith(
                  color: canMark ? AppColors.ink : AppColors.disabled,
                ),
              ),
            ),
          ),
          for (final MapEntry(key: mark, value: width) in widths.entries)
            SizedBox(
              width: width,
              child: _Box(
                semanticLabel: '${item.text}, ${mark.label}',
                value: current == mark,
                onTap: canMark && (current == null || current == mark)
                    ? () => flow.mark(item, mark)
                    : null,
              ),
            ),
        ],
      ),
    );
  }
}

class _Box extends StatelessWidget {
  const _Box({
    required this.semanticLabel,
    required this.value,
    required this.onTap,
  });
  final String semanticLabel;
  final bool value;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    label: semanticLabel,
    checked: value,
    enabled: onTap != null,
    excludeSemantics: true,
    onTap: onTap,
    child: Material(
      color: value ? AppColors.soft : Colors.transparent,
      child: InkWell(
        onTap: onTap,
        child: SizedBox(
          height: 48,
          child: ExcludeFocus(
            child: IgnorePointer(
              child: Checkbox(
                value: value,
                onChanged: onTap == null ? null : (_) {},
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

class _Summary extends StatelessWidget {
  const _Summary({required this.flow, required this.sheet});
  final VisitFlow flow;
  final VisitSheet sheet;

  @override
  Widget build(BuildContext context) {
    final left = sheet.left;
    final checked = [
      for (final item in VisitSheet.items)
        if (sheet.marks[item] == VisitMark.checked) item.text,
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _SheetHead(flow: flow, sheet: sheet, title: '${sheet.title} 점검 기록'),
        HelpHeading('다시 볼 것 ${left.length}개'),
        if (left.isEmpty) const KoText('모든 항목에 확인함을 표시했어요.', style: helpText),
        for (final item in left)
          ValueRow(
            '${item.stage.label} · ${item.text}',
            (sheet.marks[item] ?? VisitMark.unknown).label,
          ),
        const HelpHeading('다시 확인할 메모'),
        KoText(
          sheet.notes.isEmpty ? '적은 메모가 없어요.' : sheet.notes,
          style: helpText,
        ),
        HelpHeading('확인한 것 ${checked.length}개'),
        HelpList(checked),
        const SizedBox(height: 14),
        FilledButton(
          onPressed: flow.edit,
          child: Text(left.isEmpty ? '점검표 고치기' : '다시 볼 것 이어서 점검하기'),
        ),
      ],
    );
  }
}
