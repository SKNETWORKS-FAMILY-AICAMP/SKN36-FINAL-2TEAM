import 'package:flutter/foundation.dart';

import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../data/models/legal.dart';
import '../../data/models/notice.dart';
import '../../data/models/policy.dart';
import '../../data/models/recommendation.dart';
import '../../data/repositories.dart';
import '../../widgets/formatters.dart';
import '../../widgets/private_input.dart';
import '../ui_041_chat/chat_texts.dart';
import '../ui_041_chat/recommend_chat_controller.dart';
import 'contract_flow.dart';
import 'policy_flow.dart';
import 'visit_flow.dart';

/// 도우미 한지가 맡는 일. [name]은 주소의 topic 값과 같다.
enum HelpTask {
  contract('계약서 확인하기', '계약서', ' 확인', '개인정보를 직접 가려 올리면 특약을 살펴봐요'),
  legal('법률 질문하기', '법률', ' 질문', '법 조문을 찾아 할 일과 함께 알려 드려요'),
  policy('받을 수 있는 정책 찾기', '정책', ' 찾기', '지원 가능성이 있는 정책을 찾아요'),
  documents('신청 서류 준비하기', '서류', ' 준비', '내야 할 서류와 발급하는 곳을 챙겨요'),
  visit('집 점검표 쓰기', '점검표', ' 쓰기', '가기 전·보는 중·본 뒤를 챙겨요');

  const HelpTask(this.title, this.short, this.verb, this.description);
  final String title;

  /// 좁은 메뉴에 쓰는 이름. 넓으면 [verb]를 붙인다.
  final String short;
  final String verb;
  final String description;

  static HelpTask? of(String? name) =>
      values.where((task) => task.name == name).firstOrNull;
}

typedef HelpMessage = ({String text, bool fromUser});

enum SendResult {
  sent,

  /// 개인정보로 보여 아무 데도 남기지 않았다.
  private,

  /// 동네 추천이나 조건 변경이라 추천 챗봇으로 옮길지 묻는다.
  askRecommend,
}

/// UI-033 도우미 챗봇의 대화와 다섯 가지 일. 추천 챗봇과 상태를 섞지 않는다.
class AssistantController extends ChangeNotifier {
  AssistantController(this._repositories, this._recommend) {
    contract = ContractFlow(_repositories.contract, _say)..addListener(_notify);
    policy = PolicyFlow(_repositories)..addListener(_notify);
    visit = VisitFlow(
      _repositories.visits,
      isMember: () => _repositories.auth.member != null,
    )..addListener(_notify);
  }

  final AppRepositories _repositories;
  final RecommendChatController _recommend;
  late final ContractFlow contract;
  late final PolicyFlow policy;
  late final VisitFlow visit;

  HelpTask? task;
  final List<HelpMessage> messages = [];

  /// 추천 챗봇에서 가져온 조건의 이름과 값. 정책을 찾을 때 나이대만 쓴다.
  final Map<ConditionKey, String> imported = {};

  List<LegalTopic> legalTopics = const [];
  List<LegalOffice> legalOffices = const [];
  LegalAnswer? legalAnswer;

  /// 질문했지만 근거를 찾지 못했는지.
  bool foundNothing = false;
  bool isAsking = false;

  /// 알림에서 넘어와 미리 적어 둔 질문.
  String legalDraft = '';

  String? _regionItemId;
  int _askRun = 0;
  bool _disposed = false;

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    contract.dispose();
    policy.dispose();
    visit.dispose();
    super.dispose();
  }

  /// 추천 챗봇으로 옮기지 않고 남기로 했을 때.
  void stayHere() {
    _say('여기서 계속할게요. 필요한 준비를 이어가 주세요.');
    _notify();
  }

  void _say(String text) => messages.add((text: text, fromUser: false));
  void _hear(String text) => messages.add((text: text, fromUser: true));

  void start() {
    if (messages.isNotEmpty) return;
    _say('안녕하세요! 도우미 한지예요. 계약과 정책이 낯설어도 괜찮아요. 준비하고 싶은 일을 골라 주세요.');
    _notify();
  }

  /// 지금 하는 일을 다시 고르면 그 일의 첫 목록으로 간다.
  void open(HelpTask next) {
    if (task == next) {
      if (next == HelpTask.policy || next == HelpTask.documents) {
        policy.select(null);
      }
      if (next == HelpTask.visit) visit.openList();
      return;
    }
    start();
    task = next;
    _hear(next.title);
    if (next == HelpTask.contract) {
      _say('먼저 어느 동네의 계약서인지 고르고, 파일을 어떻게 쓰고 언제 지우는지 봐 주세요. 지금은 예시로만 체험해요.');
    }
    if (next == HelpTask.policy || next == HelpTask.documents) {
      policy.select(null);
    }
    if (next == HelpTask.legal) _loadLegal();
    _notify();
  }

  // ------------------------------------------------------- 추천 동네 --

  List<RecommendedRegion> get regions => _recommend.visibleRegions.isNotEmpty
      ? _recommend.visibleRegions
      : (_recommend.recentsInOrder.firstOrNull?.shown ?? const []);

  RecommendedRegion? get region =>
      regions.where((region) => region.itemId == _regionItemId).firstOrNull ??
      regions.firstOrNull;

  void setRegion(String itemId) {
    _regionItemId = itemId;
    _notify();
  }

  /// 계약서와 이어 둘 동네. 지금 추천, 고정한 추천, 최근 추천 순서로
  /// 겹치지 않게 다섯 곳까지 보여 준다(결정 21번).
  List<(RecommendedRegion, String)> get contractRegions {
    final found = <String, (RecommendedRegion, String)>{};
    void add(RecommendedRegion region, String note) {
      if (found.length < 5) {
        found.putIfAbsent(region.admCode, () => (region, note));
      }
    }

    for (final (index, region) in regions.indexed) {
      add(region, '지금 추천 ${index + 1}위');
    }
    for (final item in _recommend.recentsInOrder) {
      for (final region in item.shown) {
        add(
          region,
          item.isPinned
              ? '고정한 추천'
              : '${item.madeAt.month}월 ${item.madeAt.day}일 추천',
        );
      }
    }
    return found.values.toList();
  }

  /// 추천 카드의 정책 버튼에서 왔을 때(결정 20번).
  void openRegionPolicy(String itemId) {
    final region = _recommend.result?.find(itemId);
    if (region == null) return open(HelpTask.policy);
    start();
    _regionItemId = itemId;
    final age = _recommend.answers.request.ageBand;
    if (age != null) policy.answers.putIfAbsent('age', () => age);
    task = HelpTask.policy;
    _hear('${region.name}에서 살 때 볼 수 있는 정책을 알려 주세요.');
    _say(
      '여기는 도우미 챗봇이에요. 추천 결과는 그대로 남아 있어요. 추천받은 ${region.name}(${region.district})을 골라 두었어요.${policy.ageBand == null ? '' : ' 추천 때 알려 주신 나이대(${policy.ageBand})로 먼저 추렸어요.'}',
    );
    policy.select(null);
    _notify();
  }

  // ------------------------------------------------------- 가져온 조건 --

  void importFrom(Answers answers) {
    imported
      ..clear()
      ..addAll({
        for (final key in ConditionKey.values)
          if (answers.field(key).hasValue && answers.field(key).confirmed)
            key: describeCondition(key, answers),
      });
    if (imported.isEmpty) return;
    start();
    final age = answers.request.ageBand;
    if (age != null) policy.answer('age', age);
    _say('추천 챗봇에서 확인한 조건을 가져왔어요. 정책을 찾을 때 나이대만 쓰고, 옆 칸에서 지울 수 있어요.');
    _notify();
  }

  /// 계약서와 이어 둘 동네. 고르기 전에는 옆 칸에서 고른 동을 쓴다.
  RecommendedRegion? get contractRegion {
    final code = contract.regionCode ?? region?.admCode;
    final found = contractRegions.map((item) => item.$1);
    return found.where((region) => region.admCode == code).firstOrNull ??
        (contract.regionCode == null ? found.firstOrNull : null);
  }

  /// null이면 모두 지운다. 추천 챗봇의 조건은 그대로 둔다.
  void deleteImported([ConditionKey? key]) {
    final hadAge = imported.containsKey(ConditionKey.age);
    key == null ? imported.clear() : imported.remove(key);
    if (hadAge && !imported.containsKey(ConditionKey.age)) {
      policy.answer('age', null);
    }
    _notify();
  }

  // ------------------------------------------------------------- 정책 --

  Future<void> openPolicy(String id) async {
    start();
    task = HelpTask.policy;
    await policy.select(id);
    if (policy.selected case final found?) {
      _hear('${found.name}에 제가 해당하는지 볼래요.');
    }
    _notify();
  }

  Future<void> openPapers(String id) async {
    start();
    task = HelpTask.documents;
    await policy.select(id);
    if (policy.selected case final found?) {
      _hear('${found.name} 서류를 준비할래요.');
    }
    _notify();
  }

  /// 신청서 칸에 앞에서 답한 내용을 채운다. 모르면 적는 방법을 알려 준다.
  List<(String, String, bool)> get formRows => [
    for (final row in policy.selected?.form ?? const <PolicyFormRow>[])
      switch (_formValue(row.source)) {
        final value? => (row.label, value, true),
        null => (row.label, row.help, false),
      },
  ];

  String? _formValue(String? source) {
    final answers = policy.answers;
    String? mark(String key) =>
        switch (answers['${policy.selected!.id}.$key']) {
          'yes' => '○',
          'no' => '×',
          _ => null,
        };
    return switch (source) {
      'homeless' => switch (answers['homeless']) {
        null => null,
        'NONE' => '○ (있음)',
        _ => '× (없음)',
      },
      'wed' =>
        const ['SINGLE', 'PLANNED'].contains(answers['marital'])
            ? '×'
            : mark('wed'),
      'join' => mark('join'),
      'deposit' => switch (contract.confirmed) {
        final terms? => '${formatManwon(terms.depositWon)} (확인한 예시 계약)',
        null => null,
      },
      _ => null,
    };
  }

  // ------------------------------------------------------------- 법률 --

  Future<void> _loadLegal() async {
    if (legalTopics.isNotEmpty) return;
    try {
      final legal = _repositories.legal;
      final (topics, offices) = await (legal.topics(), legal.offices()).wait;
      legalTopics = topics;
      legalOffices = offices;
    } on ParallelWaitError {
      // 자주 묻는 질문을 못 불러와도 직접 질문할 수 있다.
    }
    _notify();
  }

  /// 개인정보로 보이면 보내지 않고 false를 준다.
  Future<bool> askLegal(String question) async {
    final text = question.trim();
    if (text.isEmpty) return true;
    if (looksPrivatePaper(text)) return false;
    final run = ++_askRun;
    task = HelpTask.legal;
    legalDraft = '';
    isAsking = true;
    _hear(text);
    _notify();
    await _loadLegal();
    try {
      final answer = await _repositories.legal.ask(text);
      if (run != _askRun) return true;
      legalAnswer = answer;
      foundNothing = answer == null;
      _say(
        answer == null
            ? '근거를 찾지 못해서 답하지 않았어요. 전문 기관에 상담해 보세요.'
            : '${answer.topic.label}에 관한 법 조문을 찾았어요. 할 일과 함께 정리했어요.',
      );
    } on DataException catch (error) {
      if (run != _askRun) return true;
      _say(error.message);
    }
    isAsking = false;
    _notify();
    return true;
  }

  // ------------------------------------------------------------- 대화 --

  Future<SendResult> send(String raw) async {
    final text = raw.trim();
    if (text.isEmpty) return SendResult.sent;
    if (looksPrivatePaper(text)) return SendResult.private;
    if (_wantsRecommend.hasMatch(text)) {
      _hear(text);
      _say('동네 추천과 조건 변경은 추천 챗봇이 도와드릴 수 있어요. 옮겨 드릴까요?');
      _notify();
      return SendResult.askRecommend;
    }
    if (_wantsSearch.hasMatch(text)) {
      _hear(text);
      _say('매물 찾기는 하지 않아요. 추천받은 동네를 직방이나 다방에서 검색해 보세요.');
      _notify();
      return SendResult.sent;
    }
    final isLegal = task == HelpTask.legal || _soundsLegal.hasMatch(text);
    // 일을 고르기 전이면 법률 질문으로 먼저 찾아본다.
    if (isLegal ||
        (task == null && await _repositories.legal.ask(text) != null)) {
      await askLegal(text);
      return SendResult.sent;
    }
    _hear(text);
    _say('아래의 시작 버튼이나 지금 단계의 확인 버튼으로 이어갈 수 있어요. 실제 파일과 개인정보는 넣지 말아 주세요.');
    _notify();
    return SendResult.sent;
  }

  /// 마이페이지의 알림에서 이어서 할 일로 넘어왔을 때.
  void openFromNotice(Notice notice) {
    start();
    _hear(
      '마이페이지의 ${notice.kind.label} 알림을 보고 왔어요. 날짜는 ${formatDate(notice.due)}이에요.',
    );
    _say('알림에 정한 일정을 참고해 도와드릴게요. 실제 계약이나 신청 조건은 직접 확인해 주세요.');
    switch (notice.action) {
      case NoticeAction.legal:
        task = HelpTask.legal;
        legalAnswer = null;
        foundNothing = false;
        legalDraft = '재계약을 준비할 때 확인할 내용이 궁금해요.';
        _loadLegal();
      case NoticeAction.policy:
        task = HelpTask.policy;
        policy.select(null);
      case NoticeAction.documents:
        task = HelpTask.documents;
        policy.select(null);
      case NoticeAction.visit:
        task = HelpTask.visit;
        visit.openList();
      case null:
        break;
    }
    _notify();
  }

  Future<void> onSignedIn() async {
    await (policy.onSignedIn(), visit.onSignedIn()).wait;
  }

  /// 로그아웃하거나 탈퇴하면 이 화면에 남은 것도 지운다.
  void clear() {
    _askRun++;
    task = null;
    messages.clear();
    imported.clear();
    legalAnswer = null;
    foundNothing = isAsking = false;
    legalDraft = '';
    _regionItemId = null;
    contract.clear();
    policy.clear();
    visit.clear();
    _notify();
  }
}

final _wantsRecommend = RegExp(
  r'동네.*추천|추천.*동네|조건.*(?:바꾸|변경|고치)|(?:월세|통근|보증금).*바꾸',
);
final _wantsSearch = RegExp(r'매물|인터넷|웹\s*검색|검색해');
final _soundsLegal = RegExp(r'법률|보증금.*돌려|근거 없');
