import '../models/conditions.dart';
import '../models/policy.dart';
import '../repositories.dart';
import 'fake_assistant_data.dart';

/// 공식 자료에서 고른 정책 다섯 개. 조건을 견주는 일은 서버가 맡을 부분이다(BL-019).
class FakePolicyRepository implements PolicyRepository {
  const FakePolicyRepository(this._data);
  final FakeAssistantData _data;

  @override
  Future<PolicyList> list({String? ageBand}) async {
    final json = await _data.load();
    final possible = <Policy>[];
    final excluded = <Policy>[];
    for (final item in json['policies'] as List) {
      final isOut = _age(item, ageBand) == Verdict.no;
      (isOut ? excluded : possible).add(_read(item));
    }
    return PolicyList(
      // 지금 신청할 수 있는 정책을 앞에 둔다.
      possible: [
        ...possible.where((policy) => policy.isOpen),
        ...possible.where((policy) => !policy.isOpen),
      ],
      excluded: excluded,
      checkedOn: json['checkedAt']['policy'] as String,
    );
  }

  @override
  Future<PolicyCheck> check(String policyId, PolicyAnswers answers) async {
    final json = await _data.load();
    final item = (json['policies'] as List).firstWhere(
      (item) => item['id'] == policyId,
      orElse: () => throw const DataException('정책을 찾지 못했어요.'),
    );
    return PolicyCheck(
      questions: _questions(item, answers),
      rows: _rows(item, answers),
    );
  }

  Policy _read(dynamic item) {
    final age = item['age'] as List?;
    return Policy(
      id: item['id'] as String,
      name: item['name'] as String,
      area: PolicyArea.values.byName(item['area'] as String),
      scope: item['scope'] as String,
      support: item['support'] as String,
      target: item['who'] as String,
      isOpen: item['open'] as bool,
      period: item['period'] as String,
      siteName: item['site'][0] as String,
      siteUrl: item['site'][1] as String,
      basis: item['basis'] as String,
      ageText: age == null ? null : '${age[0]}~${age[1]}세',
      papers: readPairs(item['docs']),
      extraPapers: readPairs(item['extra']),
      paperSource: item['docSource'] as String,
      paperTip: item['docTip'] as String?,
      form: switch (item['form']) {
        final List rows => [
          for (final [label as String, help as String] in rows)
            PolicyFormRow(
              label,
              _formHelp[help] ?? help,
              source: _formHelp.containsKey(help) ? help : null,
            ),
        ],
        _ => null,
      },
    );
  }

  List<PolicyQuestion> _questions(dynamic item, PolicyAnswers answers) {
    final marital = answers['marital'];
    final isCouple = marital == 'PLANNED' || marital == 'MARRIED';
    return [
      if (item['age'] != null)
        PolicyQuestion(
          id: 'age',
          ask: '나이대가 어떻게 되나요?',
          options: {for (final age in ageOptions) age: age},
          isList: true,
        ),
      for (final key in item['profile'] as List)
        if (key != 'income')
          profileQuestions[key]!
        else ...[
          profileQuestions[isCouple ? 'coupleIncome' : 'income']!,
          if (marital == 'PLANNED' && !_isLoan(item))
            const PolicyQuestion(
              id: 'income',
              ask: '내 세전 연소득은 얼마인가요?',
              note: '혼인신고 전에는 내 소득으로 봐요.',
              options: incomeBands,
              isList: true,
            ),
        ],
      for (final check in _checks(item, answers))
        PolicyQuestion(
          id: _key(item, check),
          ask: check['ask'] as String,
          note: check['note'] as String?,
          options: check['need'] == 'no'
              ? const {'no': '없어요', 'yes': '있어요'}
              : const {'yes': '네', 'no': '아니요'},
          canBeUnsure: check['known'] != true,
        ),
    ];
  }

  List<PolicyCheckRow> _rows(dynamic item, PolicyAnswers answers) {
    final profile = item['profile'] as List;
    final marital = answers['marital'];
    return [
      if (item['age'] case final List age)
        PolicyCheckRow(
          label: '나이 ${age[0]}~${age[1]}세',
          verdict: _age(item, answers['age']),
          reason: answers['age'] == null
              ? '나이대를 고르면 확인할 수 있어요.'
              : item['softText'] as String? ?? '공고문에서 확인해 주세요.',
          where: '신분증',
        ),
      if (profile.contains('homeless'))
        PolicyCheckRow(
          label: '무주택',
          verdict: _homeless(item, answers),
          reason: switch (answers['homeless']) {
            'SELF_AND_SPOUSE' => '같이 사는 가족의 집도 함께 봐요. 세대를 나누면 달라질 수 있어요.',
            'NONE' => '집이 있으면 대상이 아닐 수 있어요.',
            _ => '집이 있는지 가족과 함께 확인해 주세요.',
          },
          where: '주택소유확인서(청약홈)',
        ),
      if (profile.contains('householder'))
        PolicyCheckRow(
          label: '세대주',
          verdict: switch (answers['householder']) {
            'CURRENT' => Verdict.yes,
            'PLANNED' => _isLoan(item) ? Verdict.yes : Verdict.unsure,
            'NO' => Verdict.no,
            _ => Verdict.unsure,
          },
          reason: answers['householder'] == 'NO'
              ? '세대주만 신청할 수 있어요.'
              : '세대주로 바뀐 뒤에 신청할 수 있는지 확인해 주세요.',
          where: '주민등록등본',
        ),
      if (profile.contains('income'))
        PolicyCheckRow(
          label: '세전 연소득',
          verdict: _income(item, answers),
          reason: marital == null
              ? '결혼 여부와 연소득을 함께 골라야 확인할 수 있어요.'
              : _isLoan(item)
              ? '기본 5,000만 원, 신혼부부 7,500만 원 이하예요. 결혼했으면 부부 소득을 더해요.'
              : '청년 5,000만 원, 신혼부부 7,500만 원, 그 밖에는 6,000만 원 이하예요.',
          where: '소득금액증명원(홈택스)',
        ),
      for (final check in _checks(item, answers))
        if (check['need'] != 'info') _checkRow(item, check, answers),
    ];
  }

  PolicyCheckRow _checkRow(dynamic item, dynamic check, PolicyAnswers answers) {
    final answer = answers[_key(item, check)];
    final soft = check['soft'] as String?;
    final verdict = answer == null
        ? Verdict.unsure
        : answer == check['need']
        ? Verdict.yes
        : soft == null
        ? Verdict.no
        : Verdict.unsure;
    return PolicyCheckRow(
      label: check['label'] as String,
      verdict: verdict,
      reason: answer != null && soft != null
          ? soft
          : verdict != Verdict.no
          ? '아직 확인하지 않았어요.'
          : check['need'] == 'no'
          ? '해당하면 신청이 어려울 수 있어요.'
          : '공고 기준과 달라요. 공고문에서 다시 확인해 주세요.',
      where: check['where'] as String,
    );
  }

  Iterable<dynamic> _checks(dynamic item, PolicyAnswers answers) =>
      (item['checks'] as List).where(
        (check) => check['when'] == null || check['when'] == answers['marital'],
      );

  /// 정책마다 따로 묻는 답의 이름. 신청서를 채울 때도 쓴다.
  String _key(dynamic item, dynamic check) => '${item['id']}.${check['key']}';

  bool _isLoan(dynamic item) => item['id'] == 'FHI_NAT_001';

  /// 나이대가 기준 안에 다 들어가면 맞고, 일부만 걸치면 확인이 필요하다.
  Verdict _age(dynamic item, String? ageBand) {
    final limit = item['age'] as List?;
    if (limit == null) return Verdict.yes;
    if (ageBand == null) return Verdict.unsure;
    final numbers = [
      for (final match in RegExp(r'\d+').allMatches(ageBand))
        int.parse(match[0]!),
    ];
    final (from, to) = (numbers.first, numbers.elementAtOrNull(1) ?? 99);
    final [min as int, max as int] = limit;
    if (from >= min && to <= max) return Verdict.yes;
    return from <= (item['softMax'] as int? ?? max)
        ? Verdict.unsure
        : Verdict.no;
  }

  Verdict _homeless(dynamic item, PolicyAnswers answers) =>
      switch (answers['homeless']) {
        null => Verdict.unsure,
        'NONE' =>
          item['homeless'] == 'SELF' && answers['marital'] == 'MARRIED'
              ? Verdict.unsure
              : Verdict.no,
        'HOUSEHOLD' => Verdict.yes,
        _ => item['homeless'] == 'HOUSEHOLD' ? Verdict.unsure : Verdict.yes,
      };

  /// 보증료 지원은 청년 5,000만, 그 밖에는 6,000만, 신혼부부 7,500만 원이고
  /// 청년 나이는 지역마다 달라서 5,000만~6,000만 원은 확인이 필요하다.
  Verdict _income(dynamic item, PolicyAnswers answers) {
    final marital = answers['marital'];
    if (marital == null) return Verdict.unsure;
    final isLoan = _isLoan(item);
    final isCouple = marital == 'MARRIED' || (isLoan && marital == 'PLANNED');
    final band = _bandLimits[answers[isCouple ? 'coupleIncome' : 'income']];
    if (band == null) return Verdict.unsure;
    final isNewlywed = answers['${item['id']}.wed'];
    var sure = !isLoan && answers['age'] == ageOptions.last ? 6000 : 5000;
    var maybe = 6000;
    if (isCouple) {
      if (!isLoan && isNewlywed == 'yes') sure = 7500;
      maybe = !isLoan && isNewlywed == 'no' ? 6000 : 7500;
    }
    return band <= sure
        ? Verdict.yes
        : band <= maybe
        ? Verdict.unsure
        : Verdict.no;
  }
}

/// 구간의 가장 큰 금액(만 원).
const _bandLimits = {
  'LE_3600': 3600,
  'LE_5000': 5000,
  'LE_6000': 6000,
  'LE_7000': 7000,
  'LE_7500': 7500,
  'LE_8000': 8000,
  'GT_8000': 99999,
};

/// 앞에서 답한 내용으로 채우는 칸과, 답이 없을 때의 도움말.
const _formHelp = {
  'homeless': '나와 배우자의 집을 확인해 ○ 또는 ×로 적어요.',
  'wed': '혼인신고한 지 7년 이내면 ○로 적어요.',
  'join': '보증서를 보고 ○ 또는 ×로 적어요.',
  'deposit': '임대차계약서의 보증금을 적어요.',
};
