import '../../data/models/conditions.dart';
import '../../data/models/finance.dart';
import '../../data/models/recommendation.dart';
import '../../widgets/a4_page.dart';
import '../../widgets/formatters.dart';
import '../ui_041_chat/chat_texts.dart';
import '../ui_041_chat/commute_view.dart';
import 'analysis_target.dart';
import 'compare_section.dart';

/// 종합 분석 보고서에 적는 내용. 화면의 종이와 인쇄 문서가 함께 쓴다.
class Report {
  Report(this.target);
  final AnalysisTarget target;

  List<RecommendedRegion> get regions => target.regions;

  String get madeAt {
    final at = target.item.madeAt;
    return '${at.year}년 ${at.month}월 ${at.day}일 추천'
        '${target.isExample ? ' · 가상 인물 ${target.example!.name}의 예시' : ''}';
  }

  String get lead =>
      '${target.destination}까지 ${target.limit}분 안에 갈 수 있는 동네 가운데 종합 점수가 높은 ${regions.length}곳이에요.';

  List<(String, String)> get conditions {
    final answers = target.answers;
    final weights = answers.weights;
    return [
      for (final key in ConditionKey.values)
        if (answers.field(key).hasValue && key != ConditionKey.age)
          (key.label, describeCondition(key, answers)),
      (
        '비중',
        // 이름과 숫자가 서로 다른 줄로 갈라지지 않게 끊기지 않는 빈칸을 쓴다.
        '주거비\u00a0${weights.housing} · 통근\u00a0${weights.commute} · 생활\u00a0${weights.infrastructure}',
      ),
      if (answers.lifeType case final type?) ('생활유형', type.label),
    ];
  }

  /// 항목마다 가장 나은 동네. 값이 같으면 함께 적고 모두 같으면 뺀다.
  List<(String, String)> get highlights {
    const names = {
      '종합 점수': '종합 점수가 가장 높은 곳',
      '평균 통근시간': '평균 통근이 가장 짧은 곳',
      '처음 필요한 돈': '처음 필요한 돈이 가장 적은 곳',
      '한 달에 드는 돈': '한 달에 드는 돈이 가장 적은 곳',
    };
    return [
      for (final row in compareRows(target))
        if (names[row.title] case final label?)
          if ([
                for (final (index, region) in regions.indexed)
                  if (row.isBest(row.values[index])) region.name,
              ]
              case final best when best.isNotEmpty)
            (label, best.join(', ')),
    ];
  }

  /// 표의 줄: 이름과, 동네마다 (굵은 글자, 작은 글자들).
  List<(String, List<(String?, List<String>)>)> get rows {
    final answers = target.answers;
    final expenses = answers.finance[FinanceKey.expenses];
    (String, List<(String?, List<String>)>) row(
      String name,
      (String?, List<String>) Function(RecommendedRegion region) cell,
    ) => (name, [for (final region in regions) cell(region)]);
    return [
      row('통근시간', (region) {
        final commute = region.detail?.commute;
        final average = commute?.averageMinutes;
        if (commute == null || average == null) return ('확인 어려움', const []);
        return (
          '평균 ${average.round()}분',
          [
            if (!commute.hasFewPoints)
              '출발 지점에 따라 ${commute.minMinutes}~${commute.maxMinutes}분',
          ],
        );
      }),
      row('처음 필요한 돈', (region) {
        final deposit = region.detail?.depositWon;
        final total = startCost(region, target);
        return (
          formatManwon(total),
          [
            if (deposit != null)
              total == deposit
                  ? '보증금만 · 이사비 제외'
                  : '보증금 ${formatManwon(deposit)} + 이사 등 ${formatManwon(total! - deposit)}',
          ],
        );
      }),
      row('한 달에 드는 돈', (region) {
        final month = monthlyCost(region, target);
        return (
          formatManwon(month),
          [
            '월세 ${formatManwon(region.detail?.rentWon)}'
                '${expenses == null ? ' · 생활비 제외' : ' + 생활비 ${formatManwon(expenses)}'}',
            if (month != null) '1년이면 ${formatManwon(month * 12)}',
          ],
        );
      }),
      if (answers.depositWon != null || answers.rentWon != null)
        row('희망 금액과 비교', (region) => (null, [budgetLine(region)])),
      row('생활시설', (region) {
        final scores = region.detail?.groupScores ?? const {};
        String names(bool Function(double score) test) => [
          for (final MapEntry(:key, :value) in scores.entries)
            if (value != null && test(value)) key,
        ].join(', ');
        return (
          null,
          [
            for (final (level, list) in [
              ('많음', names((score) => score >= 70)),
              ('보통', names((score) => score >= 50 && score < 70)),
              ('적음', names((score) => score < 50)),
            ])
              if (list.isNotEmpty) '$level  $list',
          ],
        );
      }),
      row(
        '추천한 이유',
        (region) => (
          null,
          [
            if (region.detail?.strongest case final kind?)
              '${kind.label} 항목이 종합 점수에 가장 많이 더해진 동네예요.',
          ],
        ),
      ),
    ];
  }

  String budgetLine(RecommendedRegion region) {
    final over = [
      for (final (name, price, limit) in [
        ('보증금', region.detail?.depositWon, target.answers.depositWon),
        ('월세', region.detail?.rentWon, target.answers.rentWon),
      ])
        if (price != null && limit != null && price > limit)
          '희망 $name보다 ${formatManwon(price - limit)}',
    ];
    return over.isEmpty ? '희망 금액을 넘지 않아요' : '${over.join(', ')} 높아요';
  }

  List<String> get notes => [
    commuteExplanation,
    '${regions.sourceNote} 실제 매물·시세·정책과 다를 수 있어요. 계약 전에는 집 주소로 다시 확인해 주세요.',
  ];

  String get html {
    String grid(List<(String, String)> items, String style) =>
        '<div class="grid $style">${[for (final (name, value) in items) '<div><span>${escapeHtml(name)}</span><strong>${escapeHtml(value)}</strong></div>'].join()}</div>';
    String bar(ScoreKind kind, double? value) =>
        '<div class="bar"><span>${kind.label}</span><i><b style="width:${value ?? 0}%"></b></i><em>${value?.round() ?? '–'}</em></div>';
    String cells(Iterable<String> all) =>
        all.map((cell) => '<td>$cell</td>').join();
    final body = StringBuffer()
      ..write('<p><small>${escapeHtml(madeAt)}</small></p>')
      ..write('<h1>종합 분석 보고서</h1><p>${escapeHtml(lead)}</p>')
      ..write('<h2>내 조건</h2>${grid(conditions, 'box')}');
    if (highlights.isNotEmpty) {
      body.write('<h2>한눈에 보기</h2>${grid(highlights, 'mark')}');
    }
    body
      ..write('<h2>${regions.length > 1 ? '동네 비교' : '추천 동네'}</h2>')
      ..write('<table><thead><tr><th></th>')
      ..write(
        [
          for (final (index, region) in regions.indexed)
            '<th><small>${index + 1}위 · 서울 ${escapeHtml(region.district)}</small>${escapeHtml(region.name)}</th>',
        ].join(),
      )
      ..write('</tr></thead><tbody><tr><th>종합 점수</th>')
      ..write(
        cells([
          for (final region in regions)
            '<strong class="score">${region.totalScore?.round() ?? '–'}<small style="display:inline">점</small></strong>'
                '${[for (final kind in ScoreKind.values) bar(kind, region.detail?.scores[kind])].join()}',
        ]),
      )
      ..write('</tr>');
    for (final (name, values) in rows) {
      body.write(
        '<tr><th>$name</th>${cells([
          for (final (strong, small) in values) '${strong == null ? '' : '<strong>${escapeHtml(strong)}</strong>'}${[for (final line in small) '<small>${escapeHtml(line)}</small>'].join()}',
        ])}</tr>',
      );
    }
    body
      ..write('</tbody></table><footer>')
      ..write([for (final note in notes) '<p>$note</p>'].join())
      ..write('</footer>');
    final at = target.item.madeAt.toIso8601String().substring(0, 10);
    return a4Html(
      title: '본가탈출_종합분석보고서_${regions.first.name}_$at',
      body: body.toString(),
    );
  }
}
