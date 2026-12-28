import '../../data/models/answers.dart';
import '../../data/models/recommendation.dart';

/// 지역 분석이 보여 주는 추천 한 건. 내 추천이거나 가상 인물의 예시다.
class AnalysisTarget {
  AnalysisTarget.mine(this.item) : example = null;
  AnalysisTarget.example(ExampleRecommendation this.example)
    : item = example.item;

  final PastRecommendation item;
  final ExampleRecommendation? example;

  bool get isExample => example != null;
  String get id => item.id;
  Answers get answers => item.answers;
  List<RecommendedRegion> get regions => item.shown;
  String get destination => answers.destination ?? '출근하는 곳';
  int get limit => answers.commuteMinutes ?? 0;

  /// '세 곳 비교'처럼 보고서에 몇 곳이 있는지 알려 주는 말.
  String get countText => switch (regions.length) {
    3 => '세 곳 비교',
    2 => '두 곳 비교',
    _ => '한 곳 정리',
  };
}
