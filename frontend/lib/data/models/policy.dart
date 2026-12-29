/// 정책 분야.
enum PolicyArea {
  rent('월세'),
  deposit('전세·보증금'),
  move('이사·중개');

  const PolicyArea(this.label);
  final String label;
}

/// 청년 주거 정책 하나. 공고에 있는 내용만 담는다.
class Policy {
  const Policy({
    required this.id,
    required this.name,
    required this.area,
    required this.scope,
    required this.support,
    required this.target,
    required this.isOpen,
    required this.period,
    required this.siteName,
    required this.siteUrl,
    required this.basis,
    required this.ageText,
    required this.papers,
    required this.extraPapers,
    required this.paperSource,
    this.paperTip,
    this.form,
  });
  final String id;
  final String name;
  final PolicyArea area;

  /// '서울 공통'처럼 어디에 사는 사람이 신청하는지.
  final String scope;
  final String support;
  final String target;
  final bool isOpen;
  final String period;
  final String siteName;
  final String siteUrl;

  /// 확인할 내용을 가져온 자료.
  final String basis;

  /// '19~39세'. 나이 제한이 없으면 null이다.
  final String? ageText;

  /// 모두 내는 서류의 이름과 도움말.
  final List<(String, String)> papers;

  /// 해당할 때만 내는 서류의 이름과 '언제'.
  final List<(String, String)> extraPapers;
  final String paperSource;
  final String? paperTip;

  /// 신청서 칸의 이름과 적는 방법. 양식을 확인하지 못했으면 null이다.
  final List<PolicyFormRow>? form;
}

class PolicyFormRow {
  const PolicyFormRow(this.label, this.help, {this.source});
  final String label;
  final String help;

  /// 앞에서 답한 내용으로 채울 수 있으면 그 답의 이름.
  final String? source;
}

/// 나이로 먼저 거른 정책 목록.
class PolicyList {
  const PolicyList({
    required this.possible,
    required this.excluded,
    required this.checkedOn,
  });
  final List<Policy> possible;
  final List<Policy> excluded;
  final String checkedOn;

  Policy? find(String? id) =>
      [...possible, ...excluded].where((policy) => policy.id == id).firstOrNull;
}

/// 답의 이름과 고른 값. 답하지 않은 질문은 넣지 않는다.
typedef PolicyAnswers = Map<String, String>;

/// 저장하기를 고른 답과, 그 답이 맞다고 확인한 날.
class SavedPolicyInfo {
  const SavedPolicyInfo(this.answers, this.checkedOn);
  final PolicyAnswers answers;
  final DateTime checkedOn;

  /// 1년이 지나면 지우지 않고 그대로인지 다시 묻는다(12-28 결정).
  bool isOldOn(DateTime day) => !day.isBefore(
    DateTime(checkedOn.year + 1, checkedOn.month, checkedOn.day),
  );
}

/// 정책을 고른 뒤에 묻는 질문. 값과 보여 줄 말이 짝을 이룬다.
class PolicyQuestion {
  const PolicyQuestion({
    required this.id,
    required this.ask,
    required this.options,
    this.note,
    this.canBeUnsure = true,
    this.isList = false,
  });

  final String id;
  final String ask;
  final String? note;
  final Map<String, String> options;

  /// '잘 모르겠어요'를 고를 수 있는지. 본인이 모를 수 없는 질문이면 false다.
  final bool canBeUnsure;

  /// 고를 것이 많아 펼치는 목록으로 보여 줄지.
  final bool isList;
}

enum Verdict {
  yes('맞아요'),
  unsure('확인 필요'),
  no('맞지 않을 수 있어요');

  const Verdict(this.label);
  final String label;
}

class PolicyCheckRow {
  const PolicyCheckRow({
    required this.label,
    required this.verdict,
    required this.reason,
    required this.where,
  });
  final String label;
  final Verdict verdict;
  final String reason;

  /// 어디에서 확인하는지.
  final String where;
}

/// 지금까지의 답으로 물을 것과, 조건마다 맞는지.
class PolicyCheck {
  const PolicyCheck({required this.questions, required this.rows});
  final List<PolicyQuestion> questions;
  final List<PolicyCheckRow> rows;

  List<PolicyCheckRow> of(Verdict verdict) =>
      rows.where((row) => row.verdict == verdict).toList();
}

const incomeBands = {
  'LE_3600': '3,600만 원 이하',
  'LE_5000': '3,600만 원 초과 ~ 5,000만 원',
  'LE_6000': '5,000만 원 초과 ~ 6,000만 원',
  'LE_7000': '6,000만 원 초과 ~ 7,000만 원',
  'LE_7500': '7,000만 원 초과 ~ 7,500만 원',
  'LE_8000': '7,500만 원 초과 ~ 8,000만 원',
  'GT_8000': '8,000만 원 초과',
};

/// 여러 정책이 함께 묻는 질문. 저장하기를 고르면 이 답만 남긴다(결정 15번).
/// 값은 서버의 코드표와 같다.
const profileQuestions = {
  'homeless': PolicyQuestion(
    id: 'homeless',
    ask: '집을 가지고 있나요?',
    note: '분양권과 입주권도 집으로 봐요.',
    options: {
      'HOUSEHOLD': '같이 사는 가족 모두 없어요',
      'SELF_AND_SPOUSE': '나와 배우자만 없어요',
      'NONE': '나나 배우자 집이 있어요',
    },
  ),
  'householder': PolicyQuestion(
    id: 'householder',
    ask: '주민등록에서 세대주인가요?',
    options: {'CURRENT': '세대주예요', 'PLANNED': '곧 될 예정이에요', 'NO': '아니에요'},
  ),
  'marital': PolicyQuestion(
    id: 'marital',
    ask: '결혼했나요?',
    canBeUnsure: false,
    options: {'SINGLE': '미혼', 'PLANNED': '결혼 예정', 'MARRIED': '기혼'},
  ),
  'income': PolicyQuestion(
    id: 'income',
    ask: '세전 연소득은 얼마인가요?',
    note: '세금을 떼기 전 1년 금액이에요.',
    options: incomeBands,
    isList: true,
  ),
  'coupleIncome': PolicyQuestion(
    id: 'coupleIncome',
    ask: '두 사람의 세전 연소득을 더하면 얼마인가요?',
    note: '세금을 떼기 전 금액이에요.',
    options: incomeBands,
    isList: true,
  ),
};
