import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/contract.dart';
import '../../data/models/legal.dart';
import '../../data/models/policy.dart';
import '../../data/models/visit.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import 'assistant_controller.dart';
import 'contract_flow.dart';
import 'help_parts.dart';

/// 좁은 화면에서 근거와 준비할 것을 아래에서 올라오는 창으로 연다.
Future<void> showHelpSide(
  BuildContext context,
  AssistantController assistant,
) => showModalBottomSheet<void>(
  context: context,
  isScrollControlled: true,
  useRootNavigator: true,
  showDragHandle: true,
  backgroundColor: AppColors.side,
  builder: (context) => SizedBox(
    height: MediaQuery.sizeOf(context).height * 0.82,
    child: HelpSide(
      assistant: assistant,
      onLeave: () => Navigator.pop(context),
    ),
  ),
);

/// 지금 하는 일의 근거와 준비 상태.
class HelpSide extends StatelessWidget {
  const HelpSide({super.key, required this.assistant, this.onLeave});
  final AssistantController assistant;

  /// 아래에서 올라온 창이면, 가운데 화면이 바뀔 때 닫는다.
  final VoidCallback? onLeave;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: assistant,
    builder: (context, _) => ListView(
      padding: const EdgeInsets.fromLTRB(24, 24, 24, 24),
      children: [
        ...switch (assistant.task) {
          null => _home(),
          HelpTask.contract => _contract(context),
          HelpTask.legal => _legal(),
          HelpTask.policy => _policy(),
          HelpTask.documents => _documents(),
          HelpTask.visit => _visit(),
        },
        if ((assistant.task == null || assistant.task == HelpTask.policy) &&
            assistant.imported.isNotEmpty)
          _Imported(assistant: assistant),
        const SizedBox(height: 20),
        const Divider(),
        const SizedBox(height: 10),
        KoText(_footer, style: smallMuted),
      ],
    ),
  );

  String get _footer {
    final checked = switch (assistant.task) {
      HelpTask.policy || HelpTask.documents =>
        assistant.policy.list == null
            ? null
            : '정책을 확인한 날짜 ${assistant.policy.list!.checkedOn}',
      _ => null,
    };
    return [?checked, '이 화면의 대화는 새로고침하면 사라져요.'].join('\n');
  }

  List<Widget> _home() => [
    const CardTitle('어떤 도움을 드릴까요?'),
    const SizedBox(height: 12),
    const HelpBox(
      children: [
        KoText('확인하고, 준비하고, 직접 결정해요', style: helpStrong),
        KoText('대화 옆에서 근거와 준비할 내용을 확인할 수 있어요.', style: helpText),
      ],
    ),
    const HelpHeading('도우미 한지가 맡는 일'),
    HelpList([for (final task in HelpTask.values) task.title]),
    const SizedBox(height: 10),
    const KoText('동네 추천과 추천 조건 수정은 추천 챗봇에서 이어갈 수 있어요.', style: helpText),
  ];

  // -------------------------------------------------------------- 계약서 --

  static const _afterFields = {
    ContractStep.clauses,
    ContractStep.schedule,
    ContractStep.done,
  };

  List<Widget> _contract(BuildContext context) {
    final flow = assistant.contract;
    final clause = _afterFields.contains(flow.step)
        ? flow.clauses.elementAtOrNull(flow.clauseIndex)
        : null;
    return [
      const CardTitle('계약서 확인 순서'),
      const SizedBox(height: 8),
      const Divider(height: 1, color: AppColors.line),
      for (final step in ContractStep.values) ...[
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: KoText(
            '${step.index + 1}. ${step.label}${step == flow.step ? ' · 지금 단계' : ''}',
            style: step == flow.step
                ? helpStrong.copyWith(color: AppColors.deepGreen)
                : helpText,
          ),
        ),
        const Divider(height: 1, color: AppColors.line),
      ],
      const SizedBox(height: 10),
      KoText('가림 확인: ${_maskState(flow)}', style: helpStrong),
      if (clause != null) ...[
        HelpHeading('${clause.title}의 근거'),
        GroundList(
          grounds: [
            ...clause.grounds,
            LawGround(law: '주택임대차표준계약서', article: clause.standard),
          ],
        ),
      ],
      if (flow.step == ContractStep.start)
        const Padding(
          padding: EdgeInsets.only(top: 8),
          child: KoText(
            '개인정보는 직접 가려 주세요. 덜 가린 곳이 있으면 분석하지 않아요. 실제 파일은 읽지 않는 예시예요.',
            style: helpText,
          ),
        )
      else ...[
        if (clause == null) ...[
          const HelpHeading('지우는 때'),
          for (final (what, timing) in const [
            ('못 읽음·번호 남음', '바로'),
            ('이름·주소·서명', '1시간까지'),
            ('확인을 통과한 파일', '24시간 안'),
            ('금액·날짜·특약', '지우거나 탈퇴할 때'),
          ])
            ValueRow(what, timing),
        ],
        const SizedBox(height: 8),
        Align(
          alignment: Alignment.centerLeft,
          child: TextButton(
            onPressed: () => _clearContract(context),
            child: const Text('계약서 기록 지우기'),
          ),
        ),
      ],
    ];
  }

  String _maskState(ContractFlow flow) => switch (flow.mask?.result) {
    null => '아직 확인 전이에요',
    MaskResult.unreadable => '읽지 못했어요',
    MaskResult.numbersLeft => '덜 가린 곳이 있어요',
    _ when flow.read != null => '확인하고 분석을 시작했어요',
    MaskResult.needsAnswer => '확인할 글자가 있어요',
    MaskResult.passed => '덜 가린 곳이 보이지 않아요',
  };

  Future<void> _clearContract(BuildContext context) async {
    final agreed = await confirmDialog(
      context,
      title: '계약서 기록을 지울까요?',
      message: '올린 파일, 읽은 금액과 날짜, 특약 설명, 등록한 일정이 지워져요. 되돌릴 수 없어요.',
      confirm: '지우기',
      cancel: '그대로 두기',
    );
    if (!agreed) return;
    await assistant.contract.clear();
    if (!context.mounted) return;
    showNotice(context, '계약서 기록을 지웠어요.');
    onLeave?.call();
  }

  // ---------------------------------------------------------------- 법률 --

  List<Widget> _legal() => [
    const CardTitle('답변의 근거'),
    const SizedBox(height: 6),
    if (assistant.foundNothing)
      NoGround(offices: assistant.legalOffices)
    else if (assistant.legalAnswer case final answer?)
      GroundList(grounds: answer.grounds, cases: answer.cases)
    else ...const [
      KoText('질문하면 근거로 쓴 법 조문과 시행일, 원문 주소를 여기에 보여 드려요.', style: helpText),
      SizedBox(height: 8),
      KoText('근거를 찾지 못하면 답하지 않고 상담할 곳을 알려 드려요.', style: helpText),
    ],
  ];

  // --------------------------------------------------------- 정책과 서류 --

  List<Widget> _policy() {
    final flow = assistant.policy;
    final policy = flow.selected;
    return [
      if (assistant.region case final region?) ...[
        LabeledField(
          label: '내 추천 동네',
          helper: '지금 자료에는 구마다 다른 정책이 없어요.',
          child: SelectField<String>(
            value: region.itemId,
            options: {
              for (final each in assistant.regions)
                each.itemId: '${each.name} (${each.district})',
            },
            onChanged: (id) => assistant.setRegion(id!),
          ),
        ),
        const SizedBox(height: 18),
      ],
      if (policy == null) ...[
        const CardTitle('이렇게 골랐어요'),
        const SizedBox(height: 6),
        const KoText(
          '나이 조건이 확실히 다른 정책만 뺐어요. 소득과 재산은 정책을 고른 뒤에 물어봐요.',
          style: helpText,
        ),
        HelpHeading('관심 정책 ${flow.savedPolicies.length}개'),
        if (flow.savedPolicies.isEmpty)
          const KoText('아직 저장한 정책이 없어요.', style: helpText)
        else
          HelpList([for (final policy in flow.savedPolicies) policy.name]),
      ] else ...[
        CardTitle(policy.name),
        const SizedBox(height: 6),
        for (final row in flow.check?.rows ?? const <PolicyCheckRow>[])
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Row(
              children: [
                Expanded(child: KoText(row.label, style: helpText)),
                const SizedBox(width: 8),
                VerdictTag.of(row.verdict),
              ],
            ),
          ),
      ],
    ];
  }

  List<Widget> _documents() {
    final flow = assistant.policy;
    final policy = flow.selected;
    if (policy == null) {
      return const [
        CardTitle('서류 준비 안내'),
        SizedBox(height: 6),
        KoText('정책을 고르면 준비한 서류의 개수와 신청하는 곳을 여기에서 볼 수 있어요.', style: helpText),
      ];
    }
    return [
      CardTitle(policy.name),
      const SizedBox(height: 10),
      HelpBox(
        children: [
          KoText(
            '서류 ${policy.papers.length}가지 중 ${flow.readyPapers.length}가지 준비했어요',
            style: helpStrong,
          ),
          const KoText('신청은 직접 해 주세요. 대신 제출하지 않아요.', style: helpText),
        ],
      ),
      const HelpHeading('신청하는 곳'),
      KoText(policy.siteName, style: helpText),
      const HelpHeading('신청 기간'),
      KoText(policy.period, style: helpText),
      const SizedBox(height: 12),
      const KoText(
        '서류에는 주민등록번호와 계좌번호가 있어요. 이 대화에는 올리거나 적지 마세요.',
        style: helpText,
      ),
    ];
  }

  // -------------------------------------------------------------- 점검표 --

  List<Widget> _visit() {
    final sheet = assistant.visit.current;
    if (sheet == null || sheet.isDone) {
      return const [
        CardTitle('집 점검표'),
        SizedBox(height: 6),
        KoText('집을 보러 가기 전, 보는 중, 본 뒤에 챙길 것을 차례로 확인해요.', style: helpText),
        SizedBox(height: 8),
        KoText('표시한 내용만 모아 보여 드리고, 집이 좋은지 나쁜지는 판단하지 않아요.', style: helpText),
      ];
    }
    final left = [
      for (final item in sheet.left)
        if (sheet.marks.containsKey(item)) item,
    ];
    return [
      CardTitle('다시 볼 것 ${left.length}개'),
      const SizedBox(height: 6),
      KoText(
        left.isEmpty
            ? '‘추가 확인 필요’나 ‘미확인’으로 표시한 것이 여기에 모여요.'
            : '누르면 그 항목이 있는 단계로 가요.',
        style: helpText,
      ),
      const SizedBox(height: 10),
      for (final item in left)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: PickTile(
            title: item.text,
            note: '${item.stage.label} · ${sheet.marks[item]!.label}',
            onTap: () {
              assistant.visit.goTo(item.stage);
              onLeave?.call();
            },
          ),
        ),
    ];
  }
}

/// 추천 챗봇에서 가져온 조건. 여기서 지워도 추천 챗봇의 조건은 그대로다.
class _Imported extends StatelessWidget {
  const _Imported({required this.assistant});
  final AssistantController assistant;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const HelpHeading('추천 챗봇에서 가져온 조건'),
      const KoText('정책을 찾을 때 나이대만 써요.', style: smallMuted),
      for (final MapEntry(:key, :value) in assistant.imported.entries)
        Row(
          children: [
            Expanded(child: KoText('${key.label} · $value', style: helpText)),
            IconButton(
              onPressed: () => assistant.deleteImported(key),
              icon: const Icon(Icons.close, size: 18),
              tooltip: '가져온 ${key.label} 지우기',
            ),
          ],
        ),
      TextButton(
        onPressed: assistant.deleteImported,
        child: const Text('모두 지우기'),
      ),
      const KoText('여기서 지워도 추천 챗봇의 조건은 그대로예요.', style: smallMuted),
    ],
  );
}
