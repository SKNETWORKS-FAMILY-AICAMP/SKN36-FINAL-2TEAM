/// 답변이나 특약 설명의 근거가 된 조문.
class LawGround {
  const LawGround({
    required this.law,
    required this.article,
    this.text,
    this.effectiveOn,
    this.url,
  });
  final String law;
  final String article;

  /// 조문을 쉬운 말로 줄인 글.
  final String? text;

  /// 시행일. 법이 아니라 표준 양식이면 null이다.
  final String? effectiveOn;

  /// 원문 주소. 법이 아니라 표준 양식이면 null이다.
  final String? url;

  String get name => '$law $article';
}

/// 자주 묻는 질문 한 개.
class LegalTopic {
  const LegalTopic(this.label, this.question);
  final String label;
  final String question;
}

class LegalAnswer {
  const LegalAnswer({
    required this.topic,
    required this.answer,
    required this.checkFirst,
    required this.grounds,
    required this.cases,
    required this.todo,
    required this.papers,
  });
  final LegalTopic topic;
  final String answer;
  final String checkFirst;
  final List<LawGround> grounds;

  /// 판례의 이름과 쉬운 설명.
  final List<(String, String)> cases;
  final List<String> todo;

  /// 챙길 자료.
  final List<String> papers;
}

/// 상담할 곳.
class LegalOffice {
  const LegalOffice(this.name, this.help, this.url);
  final String name;
  final String help;
  final String url;
}

/// 계약서의 특약 한 줄과 쉬운 설명.
class ContractClause {
  const ContractClause({
    required this.title,
    required this.text,
    required this.explain,
    required this.caution,
    required this.standard,
    required this.comparison,
    required this.grounds,
  });
  final String title;
  final String text;
  final String explain;
  final String caution;

  /// 견준 표준계약서의 조항.
  final String standard;
  final String comparison;
  final List<LawGround> grounds;
}
