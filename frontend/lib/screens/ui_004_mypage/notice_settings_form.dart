import 'package:material_ui/material_ui.dart';

import '../../app/app_scope.dart';
import '../../app/theme.dart';
import '../../data/models/notice.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/date_field.dart';
import '../../widgets/formatters.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../ui_033_assistant/help_parts.dart';
import 'notice_controller.dart';

/// 알림을 받을 종류와 날짜. 저장을 눌러야 알림에 반영한다.
class NoticeSettingsForm extends StatefulWidget {
  const NoticeSettingsForm({
    super.key,
    required this.notices,
    required this.controller,
  });
  final NoticeController notices;
  final ExpansibleController controller;

  @override
  State<NoticeSettingsForm> createState() => _NoticeSettingsFormState();
}

class _NoticeSettingsFormState extends State<NoticeSettingsForm> {
  late NoticeSettings _saved = widget.notices.settings;
  late NoticeSettings _draft = _saved;
  bool _isChanged = false;
  String? _problem;
  String? _importNote;

  @override
  void didUpdateWidget(NoticeSettingsForm old) {
    super.didUpdateWidget(old);
    final now = widget.notices.settings;
    if (now == _saved) return;
    if (_isChanged) {
      // 고치는 중에 상세에서 끈 종류는 여기에서도 끈다.
      final turnedOff = _saved.enabled.difference(now.enabled);
      _draft = _draft.copyWith(enabled: _draft.enabled.difference(turnedOff));
    } else {
      _draft = now;
    }
    _saved = now;
  }

  void _change(NoticeSettings draft) => setState(() {
    _draft = draft;
    _isChanged = true;
    _problem = null;
  });

  void _turn(NoticeKind kind, bool isOn) => _change(
    _draft.copyWith(
      enabled: isOn
          ? {..._draft.enabled, kind}
          : ({..._draft.enabled}..remove(kind)),
    ),
  );

  Future<void> _save() async {
    final problem = _draft.problem;
    if (problem != null) return setState(() => _problem = problem);
    _isChanged = false;
    _importNote = null;
    await widget.notices.saveSettings(_draft);
    if (mounted) showNotice(context, '알림 설정을 저장했어요. 실제로 보내지는 않아요.');
  }

  void _importContract() {
    final terms = AppScope.of(context).assistant.contract.confirmed!;
    _change(
      _draft.copyWith(
        leaseEnd: terms.end,
        rentWon: () => terms.rentWon,
        rentDay: () => null,
      ),
    );
    _importNote = '도우미에서 확인한 계약 종료일과 월세를 채웠어요. 납입일은 짐작하지 않고 비워 두었으니 직접 골라 주세요. 저장을 눌러야 반영해요.';
  }

  @override
  Widget build(BuildContext context) {
    final assistant = AppScope.of(context).assistant;
    final hasContract = assistant.contract.confirmed != null;
    final savedPolicies = assistant.policy.saved.length;
    return Foldout(
      title: '알림 설정과 일정',
      controller: widget.controller,
      children: [
        const KoText('필요한 종류만 켜고 날짜를 직접 정해 주세요.', style: helpText),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            OutlinedButton(
              onPressed: hasContract ? _importContract : null,
              child: const Text('도우미에서 확인한 계약 가져오기'),
            ),
            OutlinedButton(
              // 저장한 실제 정책에는 아직 다음 마감 날짜가 없다.
              onPressed: savedPolicies == 0
                  ? null
                  : () => setState(
                      () => _importNote = '저장한 관심 정책은 상시 신청이거나 다음 모집 날짜가 아직 없어요. 날짜가 나오면 마감 알림을 켤 수 있어요.',
                    ),
              child: Text('관심 정책 가져오기 · $savedPolicies개'),
            ),
          ],
        ),
        if (!hasContract) ...[
          const SizedBox(height: 6),
          const KoText(
            '계약은 도우미의 계약서 확인에서 일정을 등록한 뒤에 가져올 수 있어요.',
            style: smallMuted,
          ),
        ],
        if (_importNote case final note?) ...[
          const SizedBox(height: 10),
          HelpBox(children: [KoText(note, style: helpText)]),
        ],
        _group(NoticeKind.rent, '월세 납입 알림 받기', [
          LabeledField(
            label: '매달 내는 날',
            child: SelectField<int?>(
              value: _draft.rentDay,
              options: {
                null: '골라 주세요',
                for (var day = 1; day <= 31; day++) day: '$day일',
              },
              onChanged: (day) => _change(_draft.copyWith(rentDay: () => day)),
            ),
          ),
          NumberField.money(
            label: '월세 (선택)',
            won: _draft.rentWon,
            onChanged: (won) => _change(_draft.copyWith(rentWon: () => won)),
          ),
          _lead(const [0, 1, 3, 7], _draft.rentLead, (lead) {
            _change(_draft.copyWith(rentLead: lead));
          }),
        ], '31일이 없는 달에는 마지막 날로 알려 드려요. 냈는지 자동으로 확인하지 않아요.'),
        _group(NoticeKind.renewal, '계약이 끝나기 전에 준비 알림 받기', [
          DateField(
            label: '계약 종료일',
            value: _draft.leaseEnd,
            onChanged: (date) => _change(_draft.copyWith(leaseEnd: date)),
          ),
          _lead(const [30, 60, 90], _draft.renewalLead, (lead) {
            _change(_draft.copyWith(renewalLead: lead));
          }),
        ], '개인 준비 일정이에요. 실제로 알려야 하는 기한은 계약서와 공식 안내에서 확인해 주세요.'),
        _group(
          NoticeKind.policy,
          '고른 정책의 마감 알림 받기',
          [
            _lead(const [1, 3, 7], _draft.policyLead, (lead) {
              _change(_draft.copyWith(policyLead: lead));
            }),
          ],
          '새 공고나 자격이 바뀐 것을 자동으로 찾지는 않아요.',
          [
            for (final policy in widget.notices.deadlines)
              CheckLine(
                label: policy.name,
                note: '예시 마감 ${formatDate(policy.due)}',
                value: _draft.policyIds.contains(policy.id),
                onChanged: (isOn) => _change(
                  _draft.copyWith(
                    policyIds: isOn
                        ? {..._draft.policyIds, policy.id}
                        : ({..._draft.policyIds}..remove(policy.id)),
                  ),
                ),
              ),
          ],
        ),
        _group(NoticeKind.documents, '서류를 내거나 고칠 마감 알림 받기', [
          DateField(
            label: '서류 마감일',
            value: _draft.documentDate,
            onChanged: (date) => _change(_draft.copyWith(documentDate: date)),
          ),
          _lead(const [1, 3, 7], _draft.documentLead, (lead) {
            _change(_draft.copyWith(documentLead: lead));
          }),
        ], '기관이 실제로 보낸 요청을 알아낸 알림은 아니에요.'),
        _group(NoticeKind.visit, '집 보러 가는 날 준비 알림 받기', [
          DateField(
            label: '방문 예정일',
            value: _draft.visitDate,
            onChanged: (date) => _change(_draft.copyWith(visitDate: date)),
          ),
          _lead(const [0, 1, 3], _draft.visitLead, (lead) {
            _change(_draft.copyWith(visitLead: lead));
          }),
        ], '약속을 대신 잡지 않고, 집 점검표로 이어 드려요.'),
        _group(
          NoticeKind.moving,
          '이사일에 맞춰 준비 알림 받기',
          [
            DateField(
              label: '이사 예정일',
              value: _draft.movingDate,
              onChanged: (date) => _change(_draft.copyWith(movingDate: date)),
            ),
          ],
          '체크한 기록은 이사일마다 따로 남아요.',
          [
            for (final (lead, label) in const [
              (7, '7일 전 · 예약·정산·짐 준비'),
              (1, '전날 · 열쇠·준비물 마지막 확인'),
            ])
              CheckLine(
                label: label,
                value: _draft.movingLeads.contains(lead),
                onChanged: (isOn) => _change(
                  _draft.copyWith(
                    movingLeads: isOn
                        ? {..._draft.movingLeads, lead}
                        : ({..._draft.movingLeads}..remove(lead)),
                  ),
                ),
              ),
          ],
        ),
        const SizedBox(height: 18),
        if (_problem case final problem?) ...[
          Semantics(
            liveRegion: true,
            child: KoText(problem, style: warningText),
          ),
          const SizedBox(height: 8),
        ],
        Wrap(
          spacing: 12,
          runSpacing: 6,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            FilledButton(onPressed: _save, child: const Text('알림 설정 저장하기')),
            KoText(
              _isChanged ? '고친 내용은 아직 저장 전이에요.' : '저장을 눌러야 알림에 반영해요.',
              style: smallMuted,
            ),
          ],
        ),
      ],
    );
  }

  /// 켠 종류만 칸을 펼친다.
  Widget _group(
    NoticeKind kind,
    String label,
    List<Widget> fields,
    String note, [
    List<Widget> more = const [],
  ]) {
    final isOn = _draft.enabled.contains(kind);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 14),
        const Divider(color: AppColors.line),
        HelpHeading(kind.label),
        CheckLine(
          label: label,
          value: isOn,
          onChanged: (value) => _turn(kind, value),
        ),
        if (isOn) ...[
          const SizedBox(height: 8),
          FieldGrid(children: fields),
          ...more,
          const SizedBox(height: 8),
          KoText(note, style: smallMuted),
        ],
      ],
    );
  }

  Widget _lead(List<int> days, int value, ValueChanged<int> onChanged) =>
      LabeledField(
        label: '미리 알릴 시점',
        child: SelectField<int>(
          value: value,
          options: {for (final day in days) day: day == 0 ? '당일' : '$day일 전'},
          onChanged: (day) => onChanged(day!),
        ),
      );
}
