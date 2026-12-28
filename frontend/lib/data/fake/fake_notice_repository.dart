import '../../widgets/formatters.dart';
import '../models/notice.dart';
import '../repositories.dart';
import 'fake_auth_repository.dart';

/// 정한 날짜로 알림을 계산해 메모리에만 둔다. 실제로 보내지 않는다.
/// 전에 써 본 회원이면 오늘을 기준으로 예시 일정을 채운다.
class FakeNoticeRepository implements NoticeRepository {
  FakeNoticeRepository(this._auth, {this._now = DateTime.now});
  final FakeAuthRepository _auth;
  final DateTime Function() _now;

  NoticeSettings? _settings;
  final Set<String> _read = {};
  final Set<String> _done = {};
  final Set<String> _movingChecks = {};

  DateTime get _today {
    final now = _now();
    return DateTime(now.year, now.month, now.day);
  }

  DateTime _after(int days) =>
      DateTime(_today.year, _today.month, _today.day + days);

  @override
  Future<NoticeSettings> settings() async => _settings ??= !_auth.hasUsedBefore
      ? const NoticeSettings()
      : NoticeSettings(
          enabled: const {
            NoticeKind.rent,
            NoticeKind.renewal,
            NoticeKind.policy,
          },
          rentDay: _after(1).day,
          rentWon: 600000,
          leaseEnd: _after(90),
          policyIds: const {'start'},
          documentDate: _after(2),
          visitDate: _after(1),
          movingDate: _after(7),
          isExample: true,
        );

  @override
  Future<void> saveSettings(NoticeSettings settings) async =>
      _settings = settings;

  @override
  Future<List<PolicyDeadline>> policyDeadlines() async => [
    PolicyDeadline(
      'start',
      '예시 정책 · 첫 독립 준비 지원',
      '예시 지원금 월 15만 원 · 최대 3개월',
      _after(6),
    ),
    PolicyDeadline(
      'moving',
      '예시 정책 · 청년 이사 준비',
      '예시 이사 준비비 최대 30만 원 · 1회',
      _after(36),
    ),
  ];

  @override
  Future<void> markRead(Iterable<String> ids) async => _read.addAll(ids);

  @override
  Future<void> setDone(String id, {required bool done}) async {
    if (done) {
      _done.add(id);
      _read.add(id);
    } else {
      _done.remove(id);
    }
  }

  @override
  Future<Set<String>> movingChecks(DateTime movingDate) async {
    final prefix = '${formatDate(movingDate)}|';
    return {
      for (final key in _movingChecks)
        if (key.startsWith(prefix)) key.substring(prefix.length),
    };
  }

  @override
  Future<void> setMovingCheck(
    DateTime movingDate,
    String task, {
    required bool checked,
  }) async {
    final key = '${formatDate(movingDate)}|$task';
    checked ? _movingChecks.add(key) : _movingChecks.remove(key);
  }

  @override
  Future<List<Notice>> notices() async {
    final settings = await this.settings();
    final items = [
      ..._rent(settings),
      ?_renewal(settings),
      ...await _policies(settings),
      ?_documents(settings),
      ?_visit(settings),
      ..._moving(settings),
    ];
    int order(Notice item) => item.isDone ? 2 : (item.isRead ? 1 : 0);
    return items..sort((a, b) {
      final byState = order(a).compareTo(order(b));
      return byState != 0 ? byState : a.due.compareTo(b.due);
    });
  }

  /// 알릴 때가 아니면 null. 지난 일정은 7일 동안 보여 준다.
  /// 같은 일정은 알리는 시점을 고쳐도 읽은 기록이 남도록 이름에 날짜만 넣는다.
  Notice? _make(
    NoticeSettings settings, {
    required NoticeKind kind,
    required DateTime? due,
    required int lead,
    required String Function(int days) title,
    required String summary,
    required List<String> Function(int days) body,
    required List<(String, String)> facts,
    required String doneLabel,
    String key = '',
    NoticeAction? action,
  }) {
    if (!settings.enabled.contains(kind) || due == null) return null;
    // 서머타임이 있는 곳에서도 날짜만 세도록 UTC로 바꾼다.
    final days = DateTime.utc(
      due.year,
      due.month,
      due.day,
    ).difference(DateTime.utc(_today.year, _today.month, _today.day)).inDays;
    if (days > lead || days < -7) return null;
    final id = '${kind.name}|$key|${formatDate(due)}';
    return Notice(
      id: id,
      kind: kind,
      due: due,
      daysLeft: days,
      lead: lead,
      title: title(days),
      summary: summary,
      body: body(days),
      facts: facts,
      doneLabel: doneLabel,
      action: action,
      isExample: settings.isExample,
      isRead: _read.contains(id),
      isDone: _done.contains(id),
    );
  }

  Iterable<Notice> _rent(NoticeSettings settings) sync* {
    final day = settings.rentDay;
    if (day == null) return;
    final money = formatManwon(settings.rentWon);
    for (final offset in [-1, 0, 1]) {
      final due = monthlyDue(_today, offset, day);
      final notice = _make(
        settings,
        kind: NoticeKind.rent,
        key: '$day-${settings.rentWon}',
        due: due,
        lead: settings.rentLead,
        title: (days) => switch (days) {
          < 0 => '월세 납입 여부를 확인해 주세요',
          0 => '오늘은 월세 납입일이에요',
          1 => '내일은 월세 납입일이에요',
          _ => '월세 납입일까지 $days일 남았어요',
        },
        summary: '월세 $money · 납입일 ${formatDate(due)}',
        body: (days) => [
          '직접 정한 납입일을 기준으로 ${settings.rentLead}일 전부터 알려 드려요.',
          days < 0
              ? '납입일이 지났어요. 이미 냈을 수 있으니 먼저 확인해 주세요.'
              : '낼 금액과 일정을 미리 확인해 주세요.',
          due.day != day
              ? '매월 $day일로 정했지만 이번 달에는 그 날짜가 없어서 마지막 날인 ${due.day}일로 알려 드려요.'
              : '완료 버튼은 확인 표시만 남겨요. 실제 결제나 자동이체는 하지 않아요.',
        ],
        facts: [
          ('월세', money),
          ('매달 내는 날', '$day일'),
          ('이번 납입일', formatDate(due)),
        ],
        doneLabel: '납입 확인했어요',
      );
      if (notice != null) yield notice;
    }
  }

  Notice? _renewal(NoticeSettings settings) {
    final end = settings.leaseEnd;
    if (end == null) return null;
    return _make(
      settings,
      kind: NoticeKind.renewal,
      due: end,
      lead: settings.renewalLead,
      title: (days) => days < 0 ? '등록한 계약 종료일을 확인해 주세요' : '재계약 준비를 시작해 볼까요?',
      summary: '계약 종료일 ${formatDate(end)} · ${settings.renewalLead}일 전 준비 알림',
      body: (_) => const [
        '계속 살지, 이사를 준비할지 필요한 내용을 확인해 보세요.',
        '이 알림은 직접 정한 개인 준비 일정이에요. 실제 통지 기한은 계약과 공식 안내에서 따로 확인해 주세요.',
      ],
      facts: [
        ('계약 종료일', formatDate(end)),
        ('준비 알림', '${settings.renewalLead}일 전'),
      ],
      doneLabel: '준비 내용 확인했어요',
      action: NoticeAction.legal,
    );
  }

  Future<List<Notice>> _policies(NoticeSettings settings) async => [
    for (final policy in await policyDeadlines())
      if (settings.policyIds.contains(policy.id))
        ?_make(
          settings,
          kind: NoticeKind.policy,
          key: policy.id,
          due: policy.due,
          lead: settings.policyLead,
          title: (days) =>
              days < 0 ? '예시 정책의 신청 기간이 지났어요' : '관심 정책의 신청 마감을 확인해 주세요',
          summary: '${policy.name} · 마감 ${formatDate(policy.due)}',
          body: (_) => [
            '${policy.name}: ${policy.support}.',
            '관심 정책으로 고른 예시의 마감 알림이에요. 신청 자격이 확인되거나 신청이 완료됐다는 뜻은 아니에요.',
            '정책명·금액·기간은 모두 가상 예시이며 실제 공고를 조회하지 않았어요.',
          ],
          facts: [('예시 정책', policy.name), ('예시 신청 마감', formatDate(policy.due))],
          doneLabel: '공고 확인했어요',
          action: NoticeAction.policy,
        ),
  ];

  Notice? _documents(NoticeSettings settings) {
    final due = settings.documentDate;
    if (due == null) return null;
    return _make(
      settings,
      kind: NoticeKind.documents,
      due: due,
      lead: settings.documentLead,
      title: (_) => '정책 서류 제출·보완 기한을 챙겨 주세요',
      summary: '서류 마감 ${formatDate(due)}',
      body: (_) => const [
        '직접 정한 서류 제출 또는 보완 마감일이에요. 기관에서 보완 요청이 왔다고 판단한 알림은 아니에요.',
        '필요한 서류와 준비 상태를 확인해 주세요. 제출은 직접 해 주세요.',
      ],
      facts: [('서류 마감일', formatDate(due))],
      doneLabel: '서류 일정 확인했어요',
      action: NoticeAction.documents,
    );
  }

  Notice? _visit(NoticeSettings settings) {
    final due = settings.visitDate;
    if (due == null) return null;
    return _make(
      settings,
      kind: NoticeKind.visit,
      due: due,
      lead: settings.visitLead,
      title: (_) => '집 보러 가기 전에 준비물을 챙겨요',
      summary: '방문 예정일 ${formatDate(due)}',
      body: (_) => const [
        '직접 정한 방문 날짜를 기준으로 알려 드려요. 방문 약속을 잡거나 상대방에게 메시지를 보내지 않아요.',
        '가기 전·보는 중·본 뒤 점검표에서 확인할 내용을 준비해 보세요.',
      ],
      facts: [('방문 예정일', formatDate(due))],
      doneLabel: '방문 준비 확인했어요',
      action: NoticeAction.visit,
    );
  }

  Iterable<Notice> _moving(NoticeSettings settings) sync* {
    final due = settings.movingDate;
    if (due == null) return;
    for (final lead in settings.movingLeads) {
      final notice = _make(
        settings,
        kind: NoticeKind.moving,
        key: 'lead-$lead',
        due: due,
        lead: lead,
        title: (days) => days == 0
            ? '오늘 이사할 때 확인할 일을 챙겨요'
            : lead == 1
            ? '이사 전날, 마지막으로 챙겨요'
            : '이사 전, 하나씩 준비해 볼까요?',
        summary: '이사일 ${formatDate(due)} · ${lead == 1 ? '전날' : '7일 전'} 준비',
        body: (_) => const [
          '직접 등록한 이사 날짜에 맞춘 준비 목록이에요. 확인한 항목은 같은 이사일의 목록에 함께 남아요.',
          '이사 예약이나 공과금 납부, 주소 변경 신청을 대신 하지 않아요.',
        ],
        facts: [
          ('이사 예정일', formatDate(due)),
          ('준비 단계', lead == 1 ? '전날·당일 점검' : '7일 전 준비'),
        ],
        doneLabel: '준비 목록 확인했어요',
      );
      if (notice == null || notice.daysLeft < 0) continue;
      // 전날 알림이 나오면 7일 전 알림은 거둔다.
      final hasLater = lead == 7 && settings.movingLeads.contains(1);
      if (hasLater && notice.daysLeft <= 1) continue;
      yield notice;
    }
  }
}
