import '../../data/models/answers.dart';
import '../../data/models/recommendation.dart';

/// 지역 분석이 보여 주는 추천 한 건. 내 추천이거나 가상 인물의 예시다.
class AnalysisTarget {
  AnalysisTarget.mine(this.item, {this.isKept = true}) : example = null;
  AnalysisTarget.example(ExampleRecommendation this.example)
    : item = example.item,
      isKept = true;

  final PastRecommendation item;
  final ExampleRecommendation? example;

  /// 계정의 최근 추천에 남아 있는지. 계정에 옮기지 않은 추천이면 false다.
  final bool isKept;

  bool get isExample => example != null;
  String get id => item.id;
  Answers get answers => item.answers;
  List<RecommendedRegion> get regions => item.shown;
  String get destination => answers.destination ?? '출근하는 곳';
  int get limit => answers.commuteMinutes ?? 0;

  /// 보고서는 따로 저장하지 않고 추천과 함께 지워진다. 예시에는 알릴 것이 없다.
  String? get reportNotice => isExample
      ? null
      : !isKept
      ? '계정에 옮기지 않은 추천이라 화면을 새로 열면 보고서도 사라져요. 남기려면 PDF로 저장해 주세요.'
      : item.isPinned
      ? '고정한 추천이라 새 추천을 받아도 이 보고서가 남아 있어요.'
      : '최근 추천은 10개까지 남아요. 새 추천이 쌓여 이 추천이 지워지면 보고서도 함께 사라져요. 남기려면 마이페이지의 ‘내 최근 추천’에서 고정하거나 PDF로 저장해 주세요.';

  /// '세 곳 비교'처럼 보고서에 몇 곳이 있는지 알려 주는 말.
  String get countText => switch (regions.length) {
    3 => '세 곳 비교',
    2 => '두 곳 비교',
    _ => '한 곳 정리',
  };
}
