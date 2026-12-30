import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/contract.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/date_field.dart';
import '../../widgets/formatters.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/more_section.dart';
import 'assistant_controller.dart';
import 'contract_flow.dart';
import 'help_parts.dart';
import 'mask_pages.dart';

const _toHide = ['이름', '주민등록번호', '전화번호', '상세주소(번지·건물·동·호수)', '계좌번호', '서명·도장'];
const _toKeep = ['동 이름', '보증금·월세', '계약 날짜', '특약'];

/// 올린 것과 지우는 때(결정 25번).
const contractKeeping = {
  '읽지 못했거나 번호가 남은 파일': '바로 지워요',
  '이름·주소·서명·도장만 걸린 파일': '1시간 안에 고르지 않으면 지워요',
  '확인을 통과한 파일과 읽은 글자': '24시간 안에 지워요',
  '금액·날짜·특약 설명': '내가 지우거나 탈퇴할 때까지 보관해요',
};

/// 계약서 확인하기의 지금 단계.
class ContractCard extends StatelessWidget {
  const ContractCard({super.key, required this.assistant, this.onShowSide});
  final AssistantController assistant;

  /// 옆 칸이 보이지 않는 좁은 화면에서만 받는다.
  final VoidCallback? onShowSide;

  ContractFlow get flow => assistant.contract;

  @override
  Widget build(BuildContext context) {
    final region = flow.step == ContractStep.start
        ? null
        : assistant.contractRegion?.name;
    return CardFrame(
      label: ['계약서 확인 · 예시 자료', ?region].join(' · '),
      title: _title,
      children: [
        _StepLine(flow.step),
        const SizedBox(height: 12),
        if (flow.error case final error?) ...[
          HelpAlert(
            title: '잠시 문제가 생겼어요',
            children: [KoText(error, style: helpText)],
          ),
          const SizedBox(height: 12),
        ],
        ...switch (flow.step) {
          ContractStep.start => _start(),
          ContractStep.upload => _upload(),
          ContractStep.mask => _mask(),
          ContractStep.fields => _fields(),
          ContractStep.clauses => _clauses(),
          ContractStep.schedule => [_Schedule(flow: flow)],
          ContractStep.done => _done(),
        },
      ],
    );
  }

  String get _title => switch (flow.step) {
    ContractStep.start => '어느 추천 동네의 계약서인가요?',
    ContractStep.upload => '개인정보를 가린 계약서를 올려 주세요',
    ContractStep.mask => switch (flow.mask?.result) {
      null => '덜 가린 곳이 있는지 보고 있어요',
      _ when flow.isExpired => '1시간이 지나 파일을 지웠어요',
      MaskResult.unreadable => '계약서를 읽지 못했어요',
      MaskResult.numbersLeft => '덜 가린 곳이 ${flow.mask!.found.length}곳 있어요',
      MaskResult.needsAnswer => '개인정보인지 확인해 주세요',
      MaskResult.passed => '덜 가린 곳이 보이지 않아요',
    },
    ContractStep.fields =>
      flow.read == null ? '금액과 날짜를 적어 주세요' : '금액과 날짜를 확인해 주세요',
    ContractStep.clauses => '특약을 쉽게 살펴봐요',
    ContractStep.schedule => '계약 일정을 등록할까요?',
    ContractStep.done => '예시 일정을 등록했어요',
  };

  // -------------------------------------------------------- 동네와 동의 --

  List<Widget> _start() {
    final regions = assistant.contractRegions;
    final picked = assistant.contractRegion;
    final tiles = [
      for (final (region, note) in regions)
        PickTile(
          title: region.name,
          note: '${region.district} · $note',
          selected: region.admCode == picked?.admCode,
          compact: true,
          onTap: () => flow.setRegion(region.admCode),
        ),
      PickTile(
        title: '추천과 관계없어요',
        note: '다른 동네의 계약서',
        selected: picked == null,
        compact: true,
        onTap: () => flow.setRegion(''),
      ),
    ];
    return [
      if (regions.isEmpty)
        const KoText('아직 추천받은 동네가 없어서 고르지 않고 이어가요.', style: helpText)
      else
        LayoutBuilder(
          builder: (context, box) {
            final columns = box.maxWidth >= 520 ? 4 : 2;
            const gap = 8.0;
            final width = (box.maxWidth - gap * (columns - 1)) / columns;
            return Wrap(
              spacing: gap,
              runSpacing: gap,
              children: [
                for (final tile in tiles) SizedBox(width: width, child: tile),
              ],
            );
          },
        ),
      const HelpHeading('올리기 전에 알려 드려요'),
      const ValueRow('쓰는 것', '직접 가린 계약서 파일과 거기서 읽은 글자'),
      const ValueRow('쓰는 곳', '덜 가린 곳 확인, 금액·날짜·특약 설명'),
      const Divider(),
      for (final MapEntry(key: what, value: timing) in contractKeeping.entries)
        ValueRow(what, timing),
      CheckLine(
        label: '계약서를 이렇게 쓰는 데 동의해요 (필수)',
        value: flow.hasConsent,
        onChanged: flow.setConsent,
      ),
      const KoText('동의하지 않아도 금액과 날짜를 직접 적어 일정 알림을 쓸 수 있어요.', style: smallMuted),
      const SizedBox(height: 14),
      _Buttons([
        FilledButton(
          onPressed: flow.hasConsent
              ? () {
                  flow.setRegion(picked?.admCode ?? '');
                  flow.goToUpload();
                }
              : null,
          child: const Text('동의하고 다음으로'),
        ),
        OutlinedButton(
          onPressed: flow.writeByHand,
          child: const Text('파일 없이 직접 적기'),
        ),
      ]),
    ];
  }

  // ---------------------------------------------------------- 가리고 올리기 --

  List<Widget> _upload() => [
    const KoText(
      '직접 가린 파일만 받아요. 저희가 대신 가려 드리지는 않고, 덜 가린 곳이 있는지 확인해 드려요.',
      style: helpText,
    ),
    if (flow.maskAgain.isNotEmpty) ...[
      const SizedBox(height: 12),
      HelpAlert(
        title: '지난번에 덜 가린 곳',
        children: [
          KoText(
            [for (final spot in flow.maskAgain) '${spot.place} ${spot.kind}']
                .join(', '),
            style: helpText,
          ),
        ],
      ),
    ],
    const SizedBox(height: 12),
    const TwoColumns(
      children: [
        HelpBox(
          children: [
            KoText('가려 주세요', style: helpStrong),
            HelpList(_toHide),
          ],
        ),
        HelpBox(
          children: [
            KoText('남겨 주세요', style: helpStrong),
            HelpList(_toKeep),
          ],
        ),
      ],
    ),
    const SizedBox(height: 12),
    const KoText(
      '계약서에 나오는 모든 사람의 정보를 가려 주세요. 입금계좌는 월세와 같은 줄에 있는 경우가 많으니 월세 금액은 덮지 않게 살펴 주세요.',
      style: helpText,
    ),
    const MoreSection(
      title: '가리는 방법',
      children: [
        HelpList([
          '종이: 메모지로 덮고 사진을 찍어요.',
          '사진: 색을 꽉 채운 네모로 덮어요. 형광펜이나 흐리게 하기는 글자가 비칠 수 있어요.',
          'PDF: 네모만 얹으면 글자가 파일에 남을 수 있어요. 가린 화면을 사진으로 저장해서 올려 주세요.',
        ]),
      ],
    ),
    CheckLine(
      label: '여섯 가지를 모두 직접 가렸어요',
      value: flow.saysMasked,
      onChanged: flow.setSaysMasked,
    ),
    const SizedBox(height: 8),
    _Buttons([
      for (final sample in SampleContract.values)
        if (sample == SampleContract.masked)
          FilledButton(
            onPressed: flow.saysMasked ? () => flow.upload(sample) : null,
            child: Text(sample.label),
          )
        else
          OutlinedButton(
            onPressed: flow.saysMasked ? () => flow.upload(sample) : null,
            child: Text(sample.label),
          ),
    ]),
    const SizedBox(height: 8),
    const KoText('예시 체험이라 실제 파일은 올리거나 읽지 않아요.', style: smallMuted),
    TextButton(onPressed: flow.goToStart, child: const Text('동네·동의 다시 보기')),
  ];

  // ------------------------------------------------------------- 가림 확인 --

  List<Widget> _mask() {
    final mask = flow.mask;
    if (mask == null) {
      return [
        if (flow.isBusy) ...[
          const LinearProgressIndicator(semanticsLabel: '덜 가린 곳을 찾는 중'),
          const SizedBox(height: 10),
          const KoText('확인이 끝나기 전에는 분석하지 않아요.', style: helpText),
        ] else
          _retryButtons('다시 올리기'),
      ];
    }
    if (flow.isExpired) {
      return [
        const KoText(
          '고르지 않은 파일은 오래 두지 않아요. 이어서 하려면 다시 올려 주세요.',
          style: helpText,
        ),
        const SizedBox(height: 12),
        _retryButtons('다시 올리기'),
      ];
    }
    final again = OutlinedButton(
      onPressed: flow.isBusy ? null : flow.maskOnceMore,
      child: const Text('다시 가려서 올리기'),
    );
    switch (mask.result) {
      case MaskResult.unreadable:
        return [
          const KoText(
            '글자가 흐리거나 어두워서 잘 가렸는지 확인하지 못했어요. 올린 파일은 바로 지웠어요. 밝은 곳에서 다시 찍어 올려 주세요.',
            style: helpText,
          ),
          const SizedBox(height: 12),
          _retryButtons('다시 올리기'),
        ];
      case MaskResult.numbersLeft:
        return [
          const KoText(
            '번호가 남아 있어서 올린 파일은 바로 지웠어요. 아래 자리를 가린 뒤 다시 올려 주세요.',
            style: helpText,
          ),
          MaskPages(mask: mask),
          HelpList([
            for (final spot in mask.found) '${spot.kind} · ${spot.place}',
          ], numbered: true),
          const KoText(
            '개인정보가 다시 보이지 않도록 종류와 자리만 알려 드려요. 번호는 분석에 쓰지 않으니, 잘못 찾은 것 같아도 가려 주세요.',
            style: smallMuted,
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: flow.maskOnceMore,
            child: const Text('다시 가려서 올리기'),
          ),
        ];
      case MaskResult.needsAnswer:
        return [
          KoText(
            '이름이나 주소처럼 보이는 글자가 ${mask.found.length}곳 있어요. 건물 이름이나 특약의 낱말을 잘못 찾았을 수도 있어요.',
            style: helpText,
          ),
          MaskPages(mask: mask),
          for (final (index, spot) in mask.found.indexed) ...[
            KoText(
              '${index + 1}. ${spot.kind}처럼 보여요 · ${spot.place}',
              style: helpStrong,
            ),
            CheckLine(
              label: '개인정보가 아니에요',
              value: flow.cleared.contains(index),
              onChanged: (isFine) => flow.setCleared(index, isFine),
            ),
          ],
          const KoText('올린 파일에서 그 자리를 직접 보고 골라 주세요.', style: helpText),
          const SizedBox(height: 6),
          KoText(
            '고르기 전에는 분석하지 않아요. ${_clock(mask.answerBy!)}까지 고르지 않으면 파일을 지워요.',
            style: smallMuted,
          ),
          const SizedBox(height: 12),
          _Buttons([
            FilledButton(
              onPressed: flow.canAnalyze && !flow.isBusy ? flow.analyze : null,
              child: const Text('확인하고 분석 시작하기'),
            ),
            again,
          ]),
        ];
      case MaskResult.passed:
        return [
          const KoText(
            '그래도 놓친 곳이 있을 수 있어요. 올린 파일을 한 번 더 보고, 다 가려졌으면 분석을 시작해 주세요.',
            style: helpText,
          ),
          MaskPages(mask: mask),
          KoText('분석에 쓰는 것: ${_toKeep.join(', ')}', style: helpStrong),
          const KoText('분석 시작을 누르기 전에는 분석하지 않아요.', style: smallMuted),
          const SizedBox(height: 12),
          _Buttons([
            FilledButton(
              onPressed: flow.isBusy ? null : flow.analyze,
              child: Text(flow.isBusy ? '읽고 있어요' : '분석 시작하기'),
            ),
            again,
          ]),
        ];
    }
  }

  String _clock(DateTime time) {
    final hour = time.hour % 12 == 0 ? 12 : time.hour % 12;
    return '${time.hour < 12 ? '오전' : '오후'} $hour시 ${time.minute}분';
  }

  Widget _retryButtons(String label) => _Buttons([
    FilledButton(onPressed: flow.maskOnceMore, child: Text(label)),
    TextButton(onPressed: flow.writeByHand, child: const Text('금액과 날짜만 직접 적기')),
  ]);

  // ------------------------------------------------------------ 금액과 날짜 --

  List<Widget> _fields() {
    final read = flow.read;
    return [
      KoText(
        read == null
            ? '파일이 없어서 특약은 살펴보지 못해요. 금액과 날짜를 적으면 입주일과 재계약 준비 일정은 쓸 수 있어요.'
            : '계약서와 비교해서 다르면 고쳐 주세요. 보이는 금액과 날짜는 예시예요.',
        style: helpText,
      ),
      const SizedBox(height: 14),
      FieldGrid(
        children: [
          _MoneyInput(
            flow: flow,
            label: '보증금',
            won: flow.depositWon,
            read: read?.deposit,
            onChanged: flow.setDeposit,
          ),
          _MoneyInput(
            flow: flow,
            label: '월세',
            won: flow.rentWon,
            read: read?.rent,
            onChanged: flow.setRent,
          ),
          DateField(
            label: '계약 시작일',
            value: flow.start,
            onChanged: flow.setStart,
            helper: read == null ? null : '읽은 글자: ${read.startText}',
          ),
          DateField(
            label: '계약 종료일',
            value: flow.end,
            onChanged: flow.setEnd,
            helper: read == null ? null : '읽은 글자: ${read.endText}',
          ),
        ],
      ),
      const SizedBox(height: 14),
      if (flow.fieldProblem case final problem?)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: KoText(problem, style: smallMuted),
        ),
      FilledButton(
        onPressed: flow.fieldProblem == null ? flow.confirmFields : null,
        child: Text(read == null ? '일정 등록으로 가기' : '확인하고 특약 보기'),
      ),
    ];
  }

  // ---------------------------------------------------------------- 특약 --

  List<Widget> _clauses() => [
    const KoText('확인이 필요해요. 계약 전체가 안전하거나 위험하다고 판단하지 않아요.', style: helpText),
    const KoText(
      '특약 문장은 가상이고, 표준계약서와 법 조문은 실제 내용을 쉬운 말로 줄였어요. 팀 검토 전이에요.',
      style: smallMuted,
    ),
    for (final (index, clause) in flow.clauses.indexed) ...[
      HelpHeading('${index + 1}. ${clause.title}'),
      KoText('예시 특약: “${clause.text}”', style: helpText),
      for (final (name, text) in [
        ('쉬운 설명', clause.explain),
        ('주의할 점 · 확인이 필요해요', clause.caution),
        ('표준계약서 ${clause.standard}', clause.comparison),
        for (final ground in clause.grounds) (ground.name, ground.text ?? ''),
      ])
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              KoText(name, style: helpStrong),
              KoText(text, style: helpText),
            ],
          ),
        ),
      TextButton(
        onPressed: () {
          flow.showGround(index);
          onShowSide?.call();
        },
        child: Text(
          '이 특약의 근거 자세히 보기',
          semanticsLabel: '${clause.title} 특약의 근거 자세히 보기',
        ),
      ),
      const Divider(),
    ],
    const SizedBox(height: 14),
    FilledButton(onPressed: flow.goToSchedule, child: const Text('계약 일정 등록하기')),
  ];

  List<Widget> _done() => [
    for (final (name, date) in flow.events) ValueRow(name, formatDate(date)),
    const SizedBox(height: 8),
    const KoText('실제 알림과 달력에는 등록하지 않았어요. 새로고침하면 사라져요.', style: smallMuted),
  ];
}

class _Buttons extends StatelessWidget {
  const _Buttons(this.children);
  final List<Widget> children;

  @override
  Widget build(BuildContext context) =>
      Wrap(spacing: 8, runSpacing: 8, children: children);
}

/// 여섯 단계를 한 줄로 보여 주고 지금 단계를 굵게 표시한다.
class _StepLine extends StatelessWidget {
  const _StepLine(this.step);
  final ContractStep step;

  @override
  Widget build(BuildContext context) => Semantics(
    label: '지금 단계: ${step.label}',
    excludeSemantics: true,
    child: Text.rich(
      TextSpan(
        children: [
          for (final each in ContractStep.values)
            if (each != ContractStep.done) ...[
              if (each.index > 0) const TextSpan(text: ' → '),
              TextSpan(
                text: each.label,
                style: each == step
                    ? const TextStyle(
                        fontWeight: FontWeight.w800,
                        color: AppColors.deepGreen,
                      )
                    : null,
              ),
            ],
        ],
      ),
      style: smallMuted,
    ),
  );
}

/// 금액 칸과, 계약서에서 읽은 글자. 바꿔 읽은 글자는 표시해 보여 준다.
class _MoneyInput extends StatelessWidget {
  const _MoneyInput({
    required this.flow,
    required this.label,
    required this.won,
    required this.read,
    required this.onChanged,
  });
  final ContractFlow flow;
  final String label;
  final int? won;
  final ReadMoney? read;
  final ValueChanged<int?> onChanged;

  @override
  Widget build(BuildContext context) {
    final read = this.read;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        NumberField.money(label: label, won: won, onChanged: onChanged),
        if (read != null && read.raw.isNotEmpty) ...[
          const SizedBox(height: 5),
          Text.rich(
            TextSpan(
              text: '읽은 글자: ',
              children: [
                ..._marked(read),
                if (read.isConfirmedTwice) const TextSpan(text: ' · 두 금액이 같아요'),
              ],
            ),
            style: smallMuted,
          ),
        ],
        if (won == null && read != null && read.choices.isNotEmpty) ...[
          const SizedBox(height: 6),
          const KoText(
            '한글 금액과 숫자 금액이 다르게 읽혔어요. 계약서를 보고 골라 주세요.',
            style: warningText,
          ),
          const SizedBox(height: 6),
          _Buttons([
            for (final choice in read.choices)
              OutlinedButton(
                onPressed: () => onChanged(choice),
                child: Text(formatManwon(choice)),
              ),
          ]),
        ] else if (won == null && read != null) ...[
          const SizedBox(height: 6),
          const KoText('읽지 못했어요. 계약서를 보고 적어 주세요.', style: warningText),
        ] else if (read != null && flow.needsConfirm(read, won)) ...[
          const SizedBox(height: 6),
          KoText(
            '표시한 글자를 숫자로 바꿔 ${formatManwon(won)}으로 읽었어요. 계약서와 같은지 봐 주세요.',
            style: warningText,
          ),
          const SizedBox(height: 6),
          OutlinedButton(
            onPressed: () => flow.confirmMoney(read),
            child: Text('${formatManwon(won)}이 맞아요'),
          ),
        ],
      ],
    );
  }

  /// O와 0은 똑같아 보여서, 숫자로 바꾼 글자에 바탕색을 넣는다.
  Iterable<TextSpan> _marked(ReadMoney read) sync* {
    var rest = read.raw;
    for (final part in read.changed) {
      final at = rest.indexOf(part);
      if (at < 0) continue;
      yield TextSpan(text: rest.substring(0, at));
      for (final letter in part.split('')) {
        yield TextSpan(
          text: letter,
          style: 'OoIlSB|ㅇ○'.contains(letter)
              ? const TextStyle(
                  backgroundColor: AppColors.statusWait,
                  color: AppColors.statusWaitText,
                  fontWeight: FontWeight.w800,
                )
              : null,
        );
      }
      rest = rest.substring(at + part.length);
    }
    yield TextSpan(text: rest);
  }
}

class _Schedule extends StatefulWidget {
  const _Schedule({required this.flow});
  final ContractFlow flow;

  @override
  State<_Schedule> createState() => _ScheduleState();
}

class _ScheduleState extends State<_Schedule> {
  late DateTime _moveIn = widget.flow.start!;
  late DateTime _remind = widget.flow.suggestedReminder;

  bool get _isInTerm =>
      !_remind.isBefore(widget.flow.start!) &&
      !_remind.isAfter(widget.flow.end!);

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const KoText('실제 알림은 보내지 않고, 이 화면 안에 예시 일정만 남겨요.', style: helpText),
      ValueRow('계약이 끝나는 날', formatDate(widget.flow.end!)),
      const SizedBox(height: 10),
      FieldGrid(
        children: [
          DateField(
            label: '입주 예정일',
            value: _moveIn,
            onChanged: (date) => setState(() => _moveIn = date),
          ),
          DateField(
            label: '재계약·이사 준비를 시작할 날',
            value: _remind,
            onChanged: (date) => setState(() => _remind = date),
            helper: '계약이 끝나기 90일 전으로 골라 두었어요. 바꿀 수 있어요.',
          ),
        ],
      ),
      const SizedBox(height: 12),
      const KoText(
        '재계약을 요청하거나 나가겠다고 알리는 기간은 보통 계약이 끝나기 6개월 전부터 2개월 전까지예요. 정확한 기한은 계약서와 주택임대차보호법에서 확인해 주세요.',
        style: smallMuted,
      ),
      const SizedBox(height: 12),
      if (!_isInTerm)
        const Padding(
          padding: EdgeInsets.only(bottom: 8),
          child: KoText('준비를 시작할 날은 계약 기간 안에서 골라 주세요.', style: warningText),
        ),
      FilledButton(
        onPressed: _isInTerm
            ? () => widget.flow.register(moveIn: _moveIn, remind: _remind)
            : null,
        child: const Text('예시 일정 등록하기'),
      ),
    ],
  );
}
