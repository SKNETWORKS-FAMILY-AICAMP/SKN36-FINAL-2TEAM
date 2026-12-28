enum NoticeKind {
  rent('월세 납입'),
  renewal('재계약 준비'),
  policy('정책 마감'),
  documents('서류 마감'),
  visit('방문 준비'),
  moving('이사 준비');

  const NoticeKind(this.label);
  final String label;
}

/// 알림을 받을 종류와 날짜. 날짜는 사용자가 직접 정한다.
class NoticeSettings {
  const NoticeSettings({
    this.enabled = const {},
    this.rentDay,
    this.rentWon,
    this.rentLead = 3,
    this.leaseEnd,
    this.renewalLead = 90,
    this.policyLead = 7,
    this.policyIds = const {},
    this.documentDate,
    this.documentLead = 3,
    this.visitDate,
    this.visitLead = 1,
    this.movingDate,
    this.movingLeads = const {7, 1},
    this.isExample = false,
  });

  final Set<NoticeKind> enabled;

  /// 매달 내는 날(1~31). 그날이 없는 달에는 마지막 날로 본다.
  final int? rentDay;
  final int? rentWon;
  final int rentLead;
  final DateTime? leaseEnd;
  final int renewalLead;
  final int policyLead;
  final Set<String> policyIds;
  final DateTime? documentDate;
  final int documentLead;
  final DateTime? visitDate;
  final int visitLead;
  final DateTime? movingDate;
  final Set<int> movingLeads;

  /// 체험용으로 채운 일정인지. 사용자가 저장하면 false가 된다.
  final bool isExample;

  /// 저장할 수 없으면 그 이유.
  String? get problem {
    final day = rentDay;
    if (enabled.contains(NoticeKind.rent) &&
        (day == null || day < 1 || day > 31)) {
      return '월세 납입일은 1~31 사이의 숫자로 적어 주세요.';
    }
    for (final (kind, date, label) in [
      (NoticeKind.renewal, leaseEnd, '계약 종료일'),
      (NoticeKind.documents, documentDate, '서류 마감일'),
      (NoticeKind.visit, visitDate, '방문 예정일'),
      (NoticeKind.moving, movingDate, '이사 예정일'),
    ]) {
      if (enabled.contains(kind) && date == null) {
        return '$label을 골라 주세요.';
      }
    }
    if (enabled.contains(NoticeKind.moving) && movingLeads.isEmpty) {
      return '이사 준비 알림을 받을 시점을 하나 이상 골라 주세요.';
    }
    if (enabled.contains(NoticeKind.policy) && policyIds.isEmpty) {
      return '정책 알림을 켜려면 정책을 하나 이상 골라 주세요.';
    }
    return null;
  }

  /// 비울 수 있는 칸은 함수로 받는다. `rentDay: () => null`이면 비운다.
  NoticeSettings copyWith({
    Set<NoticeKind>? enabled,
    int? Function()? rentDay,
    int? Function()? rentWon,
    int? rentLead,
    DateTime? leaseEnd,
    int? renewalLead,
    int? policyLead,
    Set<String>? policyIds,
    DateTime? documentDate,
    int? documentLead,
    DateTime? visitDate,
    int? visitLead,
    DateTime? movingDate,
    Set<int>? movingLeads,
    bool? isExample,
  }) => NoticeSettings(
    enabled: enabled ?? this.enabled,
    rentDay: rentDay == null ? this.rentDay : rentDay(),
    rentWon: rentWon == null ? this.rentWon : rentWon(),
    rentLead: rentLead ?? this.rentLead,
    leaseEnd: leaseEnd ?? this.leaseEnd,
    renewalLead: renewalLead ?? this.renewalLead,
    policyLead: policyLead ?? this.policyLead,
    policyIds: policyIds ?? this.policyIds,
    documentDate: documentDate ?? this.documentDate,
    documentLead: documentLead ?? this.documentLead,
    visitDate: visitDate ?? this.visitDate,
    visitLead: visitLead ?? this.visitLead,
    movingDate: movingDate ?? this.movingDate,
    movingLeads: movingLeads ?? this.movingLeads,
    isExample: isExample ?? this.isExample,
  );
}

/// 알림을 눌렀을 때 이어서 할 일.
enum NoticeAction {
  legal('도우미에게 준비할 내용 묻기'),
  policy('도우미에서 정책 조건 확인'),
  documents('서류 준비 목록 보기'),
  visit('방문 점검표 보기');

  const NoticeAction(this.label);
  final String label;
}

class Notice {
  const Notice({
    required this.id,
    required this.kind,
    required this.due,
    required this.daysLeft,
    required this.lead,
    required this.title,
    required this.summary,
    required this.body,
    required this.facts,
    required this.doneLabel,
    this.action,
    this.isExample = false,
    this.isRead = false,
    this.isDone = false,
  });

  final String id;
  final NoticeKind kind;
  final DateTime due;

  /// 지났으면 음수다.
  final int daysLeft;

  /// 며칠 전부터 알리는지.
  final int lead;
  final String title;
  final String summary;
  final List<String> body;
  final List<(String, String)> facts;
  final String doneLabel;
  final NoticeAction? action;
  final bool isExample;
  final bool isRead;
  final bool isDone;

  bool get isNew => !isRead && !isDone;
}

/// 마감 알림을 켤 수 있는 정책.
class PolicyDeadline {
  const PolicyDeadline(this.id, this.name, this.support, this.due);
  final String id;
  final String name;
  final String support;
  final DateTime due;
}

/// 이사 준비 목록. 이름을 따로 두어 문구를 고쳐도 체크한 기록이 남는다.
const movingTasks = {
  7: {
    'booking': '이사 방법과 예약 일정을 확인해요',
    'packing': '짐을 분류하고 포장할 물건을 정해요',
    'utilities': '관리비·공과금 정산 방법을 확인해요',
    'address': '주소 변경이 필요한 곳을 정리해요',
  },
  1: {
    'keys': '열쇠와 출입 방법, 인수 시간을 확인해요',
    'essentials': '신분증·충전기·상비약 등 따로 챙길 짐을 준비해요',
    'meters': '계량기 수치와 정산 내역을 확인할 준비를 해요',
    'handover': '집 상태와 남은 물건을 마지막으로 확인해요',
  },
};

/// [offset]달 뒤의 납입일. 그날이 없는 달이면 마지막 날이다.
DateTime monthlyDue(DateTime today, int offset, int day) {
  final lastDay = DateTime(today.year, today.month + offset + 1, 0).day;
  return DateTime(
    today.year,
    today.month + offset,
    day < lastDay ? day : lastDay,
  );
}
