import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/policy.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/more_section.dart';
import '../../widgets/sign_in.dart';
import 'assistant_controller.dart';
import 'help_parts.dart';
import 'policy_flow.dart';

/// 정책 찾기. 목록을 먼저 보여 주고, 고른 정책의 조건만 묻는다.
class PolicyCard extends StatelessWidget {
  const PolicyCard({super.key, required this.assistant});
  final AssistantController assistant;

  PolicyFlow get flow => assistant.policy;

  @override
  Widget build(BuildContext context) {
    if (flow.error case final error?) {
      return CardFrame(
        label: '지원 정책',
        title: '정책을 불러오지 못했어요',
        children: [
          KoText(error, style: helpText),
          const SizedBox(height: 12),
          FilledButton(onPressed: flow.load, child: const Text('다시 시도하기')),
        ],
      );
    }
    final list = flow.list;
    if (list == null) {
      return const CardFrame(
        label: '지원 정책',
        title: '정책을 불러오고 있어요',
        children: [LinearProgressIndicator(semanticsLabel: '불러오는 중')],
      );
    }
    final policy = flow.selected;
    return policy == null
        ? _list(context, list)
        : _PolicyDetail(assistant: assistant, policy: policy);
  }

  Widget _list(BuildContext context, PolicyList list) => CardFrame(
    label: '지원 정책 · 실제 정책 자료 ${list.possible.length + list.excluded.length}개',
    title: '지원 가능성이 있는 정책이에요',
    children: [
      const KoText(
        '확실히 안 되는 것만 빼고 보여 드려요. 정책을 고르면 신청할 때 확인하는 내용을 함께 살펴봐요.',
        style: helpText,
      ),
      if (assistant.region case final region?) ...[
        const SizedBox(height: 12),
        HelpBox(
          children: [
            KoText(
              '${region.name} (${region.district}) 기준으로 봐요.',
              style: helpStrong,
            ),
            KoText(
              '지금 자료에는 ${region.district}만의 정책이 없어서 서울과 전국 공통 정책만 보여 드려요.',
              style: helpText,
            ),
            TextButton(
              onPressed: () => context.go(AppRoutes.recommend),
              child: const Text('‹ 추천 결과로 돌아가기'),
            ),
          ],
        ),
      ],
      const SizedBox(height: 14),
      ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 260),
        child: LabeledField(
          label: '나이대',
          child: SelectField<String?>(
            value: flow.ageBand,
            options: {null: '골라 주세요', for (final age in ageOptions) age: age},
            onChanged: (age) => flow.answer('age', age),
          ),
        ),
      ),
      const SizedBox(height: 12),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          for (final area in [null, ...PolicyArea.values])
            ChoiceChip(
              label: Text(area?.label ?? '전체'),
              selected: flow.area == area,
              onSelected: (_) => flow.setArea(area),
            ),
        ],
      ),
      const SizedBox(height: 14),
      if (flow.visible.isEmpty)
        const KoText('이 분야에는 보여 드릴 정책이 없어요. 다른 분야를 골라 보세요.', style: helpText),
      for (final policy in flow.visible)
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: _PolicyTile(assistant: assistant, policy: policy),
        ),
      if (list.excluded.isNotEmpty)
        MoreSection(
          title: '나이 조건이 달라서 뺀 정책 ${list.excluded.length}개',
          children: [
            HelpList([
              for (final policy in list.excluded)
                [policy.name, ?policy.ageText].join(' · '),
            ]),
          ],
        ),
      const SizedBox(height: 6),
      const HelpBox(
        children: [
          KoText('계약이나 보증금 문제로 상담이 필요하면 132', style: helpStrong),
          KoText('대한법률구조공단의 무료 법률상담 전화예요.', style: helpText),
        ],
      ),
      const SizedBox(height: 10),
      KoText(
        '정책 내용을 확인한 날짜 ${list.checkedOn}. 신청하기 전에 공식 공고를 꼭 확인해 주세요.',
        style: smallMuted,
      ),
    ],
  );
}

class _PolicyTile extends StatelessWidget {
  const _PolicyTile({required this.assistant, required this.policy});
  final AssistantController assistant;
  final Policy policy;

  @override
  Widget build(BuildContext context) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: AppColors.paper,
      border: Border.all(color: AppColors.rule),
      borderRadius: BorderRadius.circular(12),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _PolicyHead(policy: policy, showsName: true),
        const SizedBox(height: 10),
        Wrap(
          spacing: 8,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            FilledButton(
              onPressed: () => checkPolicy(context, assistant, policy),
              child: Text(
                '해당하는지 확인하기',
                semanticsLabel: '${policy.name}에 해당하는지 확인하기',
              ),
            ),
            SavePolicyButton(flow: assistant.policy, policy: policy),
            TextButton(
              onPressed: () => showPolicySite(context, policy),
              child: Text(
                '공식 사이트 안내',
                semanticsLabel: '${policy.name} 공식 사이트 안내',
              ),
            ),
          ],
        ),
      ],
    ),
  );
}

/// 내 답을 조건과 견주는 화면을 연다. 비회원은 로그인한 뒤 고른 정책으로 바로 이어진다.
Future<void> checkPolicy(
  BuildContext context,
  AssistantController assistant,
  Policy policy,
) async {
  if (await ensureMember(context, MemberOnly.policyCheck(policy.name))) {
    await assistant.openPolicy(policy.id);
  }
}

/// 범위·분야·모집 상태와 지원 내용.
class _PolicyHead extends StatelessWidget {
  const _PolicyHead({required this.policy, this.showsName = false});
  final Policy policy;
  final bool showsName;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Wrap(
        spacing: 6,
        runSpacing: 6,
        children: [
          VerdictTag(policy.scope, Verdict.yes),
          VerdictTag(policy.area.label, Verdict.yes),
          VerdictTag(
            policy.isOpen ? '상시 신청' : '2026년 모집 끝남',
            policy.isOpen ? Verdict.yes : Verdict.no,
          ),
        ],
      ),
      const SizedBox(height: 8),
      if (showsName)
        Semantics(header: true, child: KoText(policy.name, style: helpHeading)),
      KoText(policy.support, style: helpStrong),
      const SizedBox(height: 6),
      for (final (name, text) in [('대상', policy.target), ('신청', policy.period)])
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 2),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(width: 44, child: Text(name, style: smallMuted)),
              Expanded(child: KoText(text, style: helpText)),
            ],
          ),
        ),
    ],
  );
}

/// 관심 정책은 회원만 저장한다.
class SavePolicyButton extends StatelessWidget {
  const SavePolicyButton({super.key, required this.flow, required this.policy});
  final PolicyFlow flow;
  final Policy policy;

  @override
  Widget build(BuildContext context) {
    final isSaved = flow.saved.contains(policy.id);
    return TextButton.icon(
      onPressed: () async {
        if (!await ensureMember(context)) return;
        await flow.setSaved(policy.id, !isSaved);
        if (!context.mounted) return;
        showNotice(context, isSaved ? '관심 정책에서 뺐어요.' : '관심 정책으로 저장했어요.');
      },
      icon: Icon(isSaved ? Icons.bookmark : Icons.bookmark_border, size: 19),
      label: Text(isSaved ? '관심 정책에서 빼기' : '관심 정책으로 저장'),
    );
  }
}

class _PolicyDetail extends StatelessWidget {
  const _PolicyDetail({required this.assistant, required this.policy});
  final AssistantController assistant;
  final Policy policy;

  PolicyFlow get flow => assistant.policy;

  @override
  Widget build(BuildContext context) {
    final check = flow.check;
    return CardFrame(
      label: '지원 정책',
      title: policy.name,
      children: [
        _PolicyHead(policy: policy),
        TextButton(
          onPressed: () => flow.select(null),
          child: const Text('‹ 정책 목록으로'),
        ),
        const Divider(),
        const HelpHeading('신청할 때 확인하는 내용이에요'),
        const KoText(
          '모르는 것은 ‘잘 모르겠어요’로 두거나 비워 두면 돼요. 답은 대화에 남기지 않아요.',
          style: helpText,
        ),
        if (flow.isInfoOld) _OldInfo(flow: flow),
        if (check == null)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 16),
            child: LinearProgressIndicator(semanticsLabel: '질문을 불러오는 중'),
          )
        else ...[
          for (final question in check.questions)
            _Question(
              key: ValueKey(question.id),
              question: question,
              value: flow.answers[question.id],
              onChanged: (value) => flow.answer(question.id, value),
            ),
          const SizedBox(height: 14),
          KoText('묻는 내용의 근거: ${policy.basis}', style: smallMuted),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: flow.showResult,
            child: const Text('확인 결과 보기'),
          ),
          if (flow.showsResult) ...[
            const SizedBox(height: 18),
            _Result(assistant: assistant, policy: policy, check: check),
          ],
        ],
      ],
    );
  }
}

/// 1년이 지난 답은 그대로 쓰지 않고 지금도 맞는지 묻는다.
class _OldInfo extends StatelessWidget {
  const _OldInfo({required this.flow});
  final PolicyFlow flow;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 14),
    child: HelpBox(
      children: [
        const KoText('저장한 답이 지금도 그대로인가요?', style: helpStrong),
        KoText(
          '${formatDate(flow.info!.checkedOn)}에 확인한 답이라 1년이 지났어요. 달라진 것은 마이페이지의 내 정보에서 고쳐 주세요.',
          style: helpText,
        ),
        TextButton(onPressed: flow.confirmInfo, child: const Text('그대로예요')),
      ],
    ),
  );
}

class _Question extends StatelessWidget {
  const _Question({
    super.key,
    required this.question,
    required this.value,
    required this.onChanged,
  });
  final PolicyQuestion question;
  final String? value;
  final ValueChanged<String?> onChanged;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(top: 18),
    child: Semantics(
      container: true,
      label: question.ask,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          ExcludeSemantics(child: KoText(question.ask, style: helpStrong)),
          if (question.note case final note?) KoText(note, style: smallMuted),
          const SizedBox(height: 8),
          if (question.isList)
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 340),
              child: SelectField<String?>(
                value: value,
                options: {
                  null: question.id == 'age' ? '골라 주세요' : '잘 모르겠어요',
                  ...question.options,
                },
                onChanged: onChanged,
              ),
            )
          else
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final MapEntry(key: option, value: label)
                    in <String?, String>{
                      ...question.options,
                      if (question.canBeUnsure) null: '잘 모르겠어요',
                    }.entries)
                  ChoiceChip(
                    label: Text(label),
                    selected: value == option,
                    onSelected: (_) => onChanged(option),
                  ),
              ],
            ),
        ],
      ),
    ),
  );
}

class _Result extends StatelessWidget {
  const _Result({
    required this.assistant,
    required this.policy,
    required this.check,
  });
  final AssistantController assistant;
  final Policy policy;
  final PolicyCheck check;

  @override
  Widget build(BuildContext context) {
    final no = check.of(Verdict.no);
    final unsure = check.of(Verdict.unsure);
    return Semantics(
      container: true,
      liveRegion: true,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Divider(),
          HelpHeading(
            no.isNotEmpty
                ? '기준과 다를 수 있는 조건이 있어요'
                : unsure.isNotEmpty
                ? '${unsure.length}가지만 더 확인하면 돼요'
                : '알려 주신 조건은 기준에 맞아요',
          ),
          KoText(
            [
              for (final verdict in Verdict.values)
                '${verdict.label} ${check.of(verdict).length}개',
            ].join(' · '),
            style: helpText,
          ),
          for (final row in [...no, ...unsure])
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 8,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      VerdictTag.of(row.verdict),
                      KoText(row.label, style: helpStrong),
                    ],
                  ),
                  KoText('${row.reason} 확인할 곳: ${row.where}', style: helpText),
                ],
              ),
            ),
          const SizedBox(height: 12),
          const KoText('지원 여부는 신청을 받은 기관이 서류를 보고 정해요.', style: helpStrong),
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              FilledButton(
                onPressed: () => assistant.openPapers(policy.id),
                child: const Text('필요한 서류 보기'),
              ),
              SavePolicyButton(flow: assistant.policy, policy: policy),
              TextButton(
                onPressed: () => showPolicySite(context, policy),
                child: const Text('공식 사이트 안내'),
              ),
            ],
          ),
          const SizedBox(height: 14),
          _SaveAnswers(flow: assistant.policy),
        ],
      ),
    );
  }
}

Future<void> showPolicySite(BuildContext context, Policy policy) => showSite(
  context,
  name: policy.siteName,
  message: '${policy.name}의 공고와 신청 방법은 ${policy.siteName}에서 확인해 주세요.',
  url: policy.siteUrl,
);

/// 처음에는 이번만 쓰고, 결과를 본 뒤 저장할지 고른다(결정 15번). 회원에게만 보인다.
class _SaveAnswers extends StatelessWidget {
  const _SaveAnswers({required this.flow});
  final PolicyFlow flow;

  @override
  Widget build(BuildContext context) {
    return HelpBox(
      children: switch (flow.saveStep) {
        SaveStep.once => [
          const KoText('내 답을 다음에도 쓸까요?', style: helpStrong),
          const KoText('지금은 이번만 사용해요.', style: helpText),
          TextButton(onPressed: flow.askToSave, child: const Text('저장하기')),
        ],
        SaveStep.consent => [
          const KoText('저장하기 전에 확인해 주세요', style: helpStrong),
          const HelpList([
            '저장하는 것: 무주택, 세대주, 혼인 여부, 연소득 구간',
            '쓰는 곳: 정책 조건을 비교할 때',
            '지우는 때: 내가 지우거나 탈퇴할 때. 1년이 지나면 그대로인지 다시 물어요.',
            '저장하지 않아도 결과는 똑같이 볼 수 있어요.',
          ]),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              FilledButton(
                onPressed: () async {
                  await flow.saveAnswers();
                  if (context.mounted) showNotice(context, '내 답을 저장했어요.');
                },
                child: const Text('동의하고 저장하기'),
              ),
              TextButton(
                onPressed: flow.useOnce,
                child: const Text('이번만 사용하기'),
              ),
            ],
          ),
        ],
        SaveStep.saved => [
          const KoText('내 답을 저장했어요', style: helpStrong),
          KoText(
            '확인한 날짜 ${formatDate(flow.info!.checkedOn)} · 다음에 다른 정책을 볼 때 다시 묻지 않아요. 1년이 지나면 그대로인지 다시 물어요. 마이페이지의 내 정보에서 고치거나 지울 수 있어요.',
            style: helpText,
          ),
          TextButton(
            onPressed: () async {
              await flow.deleteInfo();
              if (context.mounted) showNotice(context, '저장한 답을 지웠어요.');
            },
            child: const Text('저장한 답 지우기'),
          ),
        ],
      },
    );
  }
}
