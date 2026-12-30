import 'package:go_router/go_router.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/router.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/policy.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/formatters.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../ui_033_assistant/help_parts.dart';
import '../ui_033_assistant/policy_flow.dart';
import 'page_heading.dart';

/// 마이페이지의 내 정보. 저장한 것을 보고, 고치고, 지운다.
class ProfilePage extends StatelessWidget {
  const ProfilePage({super.key});

  @override
  Widget build(BuildContext context) {
    final policy = AppScope.of(context).assistant.policy;
    return ListenableBuilder(
      listenable: policy,
      builder: (context, _) => Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const PageHeading(
            title: '내 정보',
            note: '저장한 정책과 내가 남긴 정보를 보고, 고치거나 지울 수 있어요.',
          ),
          _Section(
            title: '관심 정책 ${policy.saved.length}개',
            child: _SavedPolicies(flow: policy),
          ),
          const _Section(
            title: '기본 정보',
            note: '모두 적지 않아도 돼요. 나중에 골라도 괜찮아요.',
            child: _BasicInfo(),
          ),
          _Section(
            title: '정책 추가 정보',
            note: '정책 조건을 볼 때 ‘저장하기’를 고른 내용이에요. 지워도 관심 정책은 그대로 남아요.',
            child: _PolicyInfo(flow: policy),
          ),
          const _Section(title: '계정', child: _Account()),
        ],
      ),
    );
  }
}

class _Section extends StatelessWidget {
  const _Section({required this.title, required this.child, this.note});
  final String title;
  final String? note;
  final Widget child;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 26),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Divider(),
        const SizedBox(height: 14),
        CardTitle(title),
        if (note case final note?) KoText(note, style: smallMuted),
        const SizedBox(height: 12),
        child,
      ],
    ),
  );
}

class _SavedPolicies extends StatefulWidget {
  const _SavedPolicies({required this.flow});
  final PolicyFlow flow;

  @override
  State<_SavedPolicies> createState() => _SavedPoliciesState();
}

class _SavedPoliciesState extends State<_SavedPolicies> {
  Policy? _removed;

  PolicyFlow get flow => widget.flow;

  @override
  void initState() {
    super.initState();
    if (flow.list == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => flow.load());
    }
  }

  void _check(String id) {
    AppScope.of(context).assistant.openPolicy(id);
    context.go(AppRoutes.assistant);
  }

  Future<void> _remove(Policy policy) async {
    setState(() => _removed = policy);
    await flow.setSaved(policy.id, false);
  }

  Future<void> _undo(Policy policy) async {
    setState(() => _removed = null);
    await flow.setSaved(policy.id, true);
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      if (_removed case final policy?)
        Semantics(
          liveRegion: true,
          child: Wrap(
            spacing: 10,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              KoText('${withObject(policy.name)} 뺐어요.', style: helpText),
              TextButton(
                onPressed: () => _undo(policy),
                child: const Text('되돌리기'),
              ),
            ],
          ),
        ),
      if (flow.error case final error?) ...[
        KoText(error, style: warningText),
        TextButton(onPressed: flow.load, child: const Text('다시 시도하기')),
      ] else if (flow.saved.isEmpty)
        HelpBox(
          children: [
            const KoText('저장한 정책이 없어요.', style: helpStrong),
            const KoText(
              '도우미 챗봇에서 정책을 보다가 관심 정책으로 저장하면 여기에 모여요.',
              style: helpText,
            ),
            const SizedBox(height: 8),
            OutlinedButton(
              onPressed: () => context.go(AppRoutes.assistantPolicyList),
              child: const Text('도우미 챗봇에서 정책 알아보기'),
            ),
          ],
        ),
      for (final policy in flow.savedPolicies) _tile(policy),
      if (flow.savedPolicies.isNotEmpty)
        KoText(
          '${flow.list!.checkedOn}에 확인한 내용이에요. 신청하기 전에 공식 공고를 다시 확인해 주세요.',
          style: smallMuted,
        ),
    ],
  );

  Widget _tile(Policy policy) => Container(
    margin: const EdgeInsets.only(bottom: 10),
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: AppColors.paper,
      border: Border.all(color: AppColors.rule),
      borderRadius: BorderRadius.circular(12),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        StatusTag(
          policy.isOpen ? '지금 신청할 수 있어요' : '다음 모집을 기다려요',
          waiting: !policy.isOpen,
        ),
        const SizedBox(height: 6),
        KoText(policy.name, style: helpHeading),
        KoText(policy.support, style: helpText),
        KoText(policy.period, style: smallMuted),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            OutlinedButton(
              onPressed: () => _check(policy.id),
              child: const Text('조건 확인하기'),
            ),
            TextButton(
              onPressed: () => _remove(policy),
              child: Text('빼기', semanticsLabel: '${policy.name} 빼기'),
            ),
          ],
        ),
      ],
    ),
  );
}

/// 이름, 고를 수 있는 것, 고르지 않았을 때의 말.
typedef _Choice = (String label, Map<String, String> options, String empty);

class _Selects extends StatelessWidget {
  const _Selects({
    required this.choices,
    required this.values,
    required this.onChanged,
  });
  final Map<String, _Choice> choices;
  final Map<String, String> values;
  final void Function(String key, String? value) onChanged;

  @override
  Widget build(BuildContext context) => FieldGrid(
    children: [
      for (final MapEntry(:key, value: (label, options, empty))
          in choices.entries)
        LabeledField(
          label: label,
          child: SelectField<String?>(
            value: values[key],
            options: {null: empty, ...options},
            onChanged: (value) => onChanged(key, value),
          ),
        ),
    ],
  );
}

class _BasicInfo extends StatefulWidget {
  const _BasicInfo();

  @override
  State<_BasicInfo> createState() => _BasicInfoState();
}

class _BasicInfoState extends State<_BasicInfo> {
  static final Map<String, _Choice> _choices = {
    for (final (key, label, options) in const [
      ('age', '나이대', ageOptions),
      ('job', '하는 일', jobOptions),
      ('household', '함께 살 사람', householdOptions),
    ])
      key: (label, {for (final option in options) option: option}, '정하지 않음'),
  };
  Map<String, String>? _values;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_values == null) _load();
  }

  Future<void> _load() async {
    final info = await AppScope.of(context).repositories.profile.basicInfo();
    if (mounted) setState(() => _values = {...info});
  }

  Future<void> _save() async {
    await AppScope.of(context).repositories.profile.saveBasicInfo(_values!);
    if (mounted) showNotice(context, '기본 정보를 저장했어요.');
  }

  @override
  Widget build(BuildContext context) {
    final fields = [
      for (final MapEntry(:key, value: (label, options, empty))
          in _choices.entries)
        LabeledField(
          label: label,
          child: SelectField<String?>(
            value: (_values ?? const {})[key],
            options: {null: empty, ...options},
            onChanged: (value) => setState(
              () =>
                  value == null ? _values?.remove(key) : _values?[key] = value,
            ),
          ),
        ),
    ];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        LayoutBuilder(
          builder: (context, box) {
            if (box.maxWidth >= 640) {
              return Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final (index, field) in fields.indexed) ...[
                    if (index > 0) const SizedBox(width: 12),
                    Expanded(child: field),
                  ],
                ],
              );
            }
            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final (index, field) in fields.indexed) ...[
                  if (index > 0) const SizedBox(height: 12),
                  field,
                ],
              ],
            );
          },
        ),
        const SizedBox(height: 14),
        Align(
          alignment: Alignment.centerRight,
          child: FilledButton(
            onPressed: _values == null ? null : _save,
            child: const Text('기본 정보 저장'),
          ),
        ),
      ],
    );
  }
}

class _PolicyInfo extends StatefulWidget {
  const _PolicyInfo({required this.flow});
  final PolicyFlow flow;

  @override
  State<_PolicyInfo> createState() => _PolicyInfoState();
}

class _PolicyInfoState extends State<_PolicyInfo> {
  static const _names = {
    'homeless': '집 소유',
    'householder': '세대주',
    'marital': '혼인',
    'income': '내 세전 연소득',
    'coupleIncome': '두 사람의 세전 연소득',
  };

  /// 고치는 중이 아니면 null이다.
  Map<String, String>? _draft;

  /// 혼자면 내 소득만, 결혼했거나 할 예정이면 두 사람의 소득만 본다.
  Map<String, _Choice> _choices(Map<String, String> values) {
    final isCouple = const {'PLANNED', 'MARRIED'}.contains(values['marital']);
    return {
      for (final MapEntry(:key, value: question) in profileQuestions.entries)
        if (key != (isCouple ? 'income' : 'coupleIncome'))
          key: (
            _names[key]!,
            question.options,
            question.canBeUnsure ? '잘 모르겠어요' : '선택하지 않음',
          ),
    };
  }

  Future<void> _delete() async {
    final agreed = await confirmDialog(
      context,
      title: '정책 추가 정보를 지울까요?',
      message: '집 소유, 세대주, 혼인, 연소득 답이 모두 지워지고 되돌릴 수 없어요. 관심 정책은 그대로 남아요.',
      confirm: '추가 정보 지우기',
      cancel: '그대로 두기',
    );
    if (!agreed) return;
    await widget.flow.deleteInfo();
    if (mounted) showNotice(context, '정책 추가 정보를 지웠어요.');
  }

  Future<void> _save() async {
    final draft = _draft!;
    final keys = _choices(draft).keys;
    setState(() => _draft = null);
    await widget.flow.saveInfo({for (final key in keys) key: ?draft[key]});
    if (mounted) showNotice(context, '정책 추가 정보를 고쳤어요.');
  }

  @override
  Widget build(BuildContext context) {
    final saved = widget.flow.info;
    if (saved == null) {
      return const HelpBox(
        children: [
          KoText('저장한 정책 추가 정보가 없어요.', style: helpStrong),
          KoText(
            '도우미 챗봇에서 정책을 자세히 볼 때 ‘저장하기’를 고르면 여기에서 고치거나 지울 수 있어요.',
            style: helpText,
          ),
        ],
      );
    }
    final info = saved.answers;
    final draft = _draft;
    final choices = _choices(draft ?? info);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (draft == null)
          for (final MapEntry(:key, value: (label, options, empty))
              in choices.entries)
            ValueRow(label, options[info[key]] ?? empty)
        else
          _Selects(
            choices: choices,
            values: draft,
            onChanged: (key, value) => setState(
              () => value == null ? draft.remove(key) : draft[key] = value,
            ),
          ),
        const SizedBox(height: 8),
        KoText(
          '확인한 날짜 ${formatDate(saved.checkedOn)} · 1년이 지나면 그대로인지 다시 물어요. 내가 지우거나 탈퇴하면 지워져요.',
          style: smallMuted,
        ),
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: draft == null
              ? [
                  OutlinedButton(
                    onPressed: () => setState(() => _draft = {...info}),
                    child: const Text('고치기'),
                  ),
                  TextButton(onPressed: _delete, child: const Text('모두 지우기')),
                ]
              : [
                  FilledButton(onPressed: _save, child: const Text('고친 내용 저장')),
                  OutlinedButton(
                    onPressed: () => setState(() => _draft = null),
                    child: const Text('취소'),
                  ),
                ],
        ),
      ],
    );
  }
}

class _Account extends StatelessWidget {
  const _Account();

  Future<void> _signOut(BuildContext context) async {
    final agreed = await confirmDialog(
      context,
      title: '로그아웃할까요?',
      message: '저장한 추천과 알림은 계정에 남아요.',
      confirm: '로그아웃',
    );
    if (!agreed || !context.mounted) return;
    await AppScope.of(context).auth.signOut();
    if (!context.mounted) return;
    showNotice(context, '로그아웃했어요.');
    context.go(AppRoutes.home);
  }

  Future<void> _leave(BuildContext context) async {
    final agreed = await showAppDialog<bool>(
      context,
      title: '정말 탈퇴할까요?',
      children: const [_LeaveForm()],
    );
    if (agreed != true || !context.mounted) return;
    await AppScope.of(context).auth.leave();
    if (!context.mounted) return;
    showNotice(context, '탈퇴 요청을 받았어요. 저장한 내용을 지웠어요. (체험)');
    context.go(AppRoutes.home);
  }

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      KoText(
        '${AppScope.of(context).auth.member?.nickname ?? ''} · 카카오로 로그인',
        style: helpStrong,
      ),
      const KoText('체험 계정이라 새로고침하면 모두 처음으로 돌아가요.', style: helpText),
      const SizedBox(height: 12),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          OutlinedButton(
            onPressed: () => _signOut(context),
            child: const Text('로그아웃'),
          ),
          TextButton(
            onPressed: () => _leave(context),
            style: TextButton.styleFrom(foregroundColor: AppColors.error),
            child: const Text('회원 탈퇴'),
          ),
        ],
      ),
    ],
  );
}

class _LeaveForm extends StatefulWidget {
  const _LeaveForm();

  @override
  State<_LeaveForm> createState() => _LeaveFormState();
}

class _LeaveFormState extends State<_LeaveForm> {
  bool _hasRead = false;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const KoText('탈퇴하면 아래 내용이 지워지고 되돌릴 수 없어요.', style: dialogText),
      const SizedBox(height: 6),
      const HelpList(['추천 결과와 보고서', '관심 정책과 정책 추가 정보', '계약·일정, 집 점검표와 알림']),
      CheckLine(
        label: '지워지는 내용을 확인했어요',
        value: _hasRead,
        onChanged: (value) => setState(() => _hasRead = value),
      ),
      const KoText(
        '실제 서비스에서는 카카오로 본인 확인을 한 번 더 하고, 카카오와의 연결도 끊어요. 지금은 실제 계정을 지우지 않아요.',
        style: smallMuted,
      ),
      const SizedBox(height: 18),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          FilledButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('탈퇴하지 않기'),
          ),
          OutlinedButton(
            onPressed: _hasRead ? () => Navigator.pop(context, true) : null,
            style: OutlinedButton.styleFrom(foregroundColor: AppColors.error),
            child: const Text('회원 탈퇴하기'),
          ),
        ],
      ),
    ],
  );
}
