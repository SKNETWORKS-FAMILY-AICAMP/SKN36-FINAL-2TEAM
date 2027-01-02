import 'package:material_ui/material_ui.dart';

import '../../data/models/life_type.dart';
import '../../data/repositories.dart';

const _stations = {
  '강남역': [127.027539, 37.497958],
  '서울역': [126.972533, 37.55315],
  '여의도': [126.924318, 37.521578],
};
const _housing = {
  'OFFICETEL': '오피스텔',
  'APARTMENT': '아파트',
  'MULTI_FAMILY': '연립·다세대',
};
const _labels = {
  'monthly_income': '실수령액',
  'monthly_expenses_won': '생활비',
  'savings_goal_won': '저축 목표',
  'monthly_support_won': '매월 지원',
  'one_time_support_won': '일회 지원',
  'assets': '자산',
  'emergency_reserve_won': '비상금',
};
const _kinds = {'housing': '주거비', 'commute': '통근', 'life': '생활'};
const _choices = {
  'SEARCH_LOW_COST': '저렴한 지역도 보기',
  'PRIORITIZE_HOUSING': '주거비 우선 고려',
  'RELAX_CONDITIONS': '주거·통근 조건 수정',
  'ADD_SUPPORT': '지원금 추가',
  'PLAN_INDEPENDENCE': '독립 준비 계획',
  'KEEP_CONDITIONS': '현재 조건 유지',
};
const _titles = [
  '회원 추천',
  '내 월세 예산',
  '주거와 통근 조건',
  '우선순위',
  '생활 습관',
  '입력 확인',
  '생활 유형',
  '추천 결과',
];

class MemberConversation extends StatefulWidget {
  const MemberConversation({super.key, required this.api});
  final MemberWorkflowRepository api;
  @override
  State<MemberConversation> createState() => _MemberState();
}

class _MemberState extends State<MemberConversation> {
  MemberWorkflowRepository get api => widget.api;
  MemberData state = {}, finance = {}, result = {};
  String error = '', reply = '', station = '강남역', kind = 'OFFICETEL';
  String? selected;
  bool busy = false, revisionSaved = false, overrun = false;
  final order = <String>[];
  final fields = List.generate(8, (_) => TextEditingController());
  int get step => state['current_step'] ?? 0;
  bool allowed(String name) =>
      (state['available_actions'] ?? []).contains(name);
  String money(dynamic value) => value == null ? '미확인' : '${value / 10000}만 원';

  @override
  void initState() {
    super.initState();
    if (api.lab) {
      final examples = [
        '월급 250만원 생활비 130만원 저축 50만원',
        '1000',
        '70',
        '20',
        '30',
        '45',
        '운동, 헬스장',
      ];
      for (int i = 0; i < examples.length; i++) {
        fields[i].text = examples[i];
      }
    }
  }

  @override
  void dispose() {
    api.clear();
    for (final field in fields) {
      field.dispose();
    }
    super.dispose();
  }

  // 사용자가 두 번 눌러도 같은 설계나 추천을 중복 생성하지 않는다.
  Future<void> run(Future<void> Function() task) async {
    if (busy) return;
    setState(() {
      busy = true;
      error = '';
    });
    try {
      await task();
    } catch (e) {
      error = e is StateError
          ? e.message
          : '연결과 입력값을 확인해 주세요. 요청을 자동으로 반복하지 않았어요.';
      if (step != 0 && mounted) {
        try {
          state = await api.refresh();
        } catch (_) {
          error = '로그인이나 연결을 확인하고 다시 시작해 주세요.';
        }
      }
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Widget button(String text, Future<void> Function() task) =>
      FilledButton(onPressed: busy ? null : () => run(task), child: Text(text));
  Widget input(int i, String label) => TextField(
    enabled: !busy,
    controller: fields[i],
    decoration: InputDecoration(
      labelText: label,
      border: const OutlineInputBorder(),
    ),
  );
  int number(int i) {
    final n = int.tryParse(fields[i].text.trim());
    if (n == null || n < 0) throw StateError('금액, 면적과 시간은 0 이상의 정수로 적어 주세요.');
    return n;
  }

  Future<void> sendFinance() async {
    final data = await api.message(fields[0].text.trim());
    reply = data['assistant_message']['content'];
    final values = data['context']['values'];
    finance = {
      for (final key in _labels.keys)
        if (values[key] != null) key: values[key],
    };
    if (mounted) fields[0].clear();
    state = await api.refresh();
  }

  Future<void> home() async {
    final p = _stations[station]!;
    if (number(3) > number(4) || number(4) == 0 || number(5) == 0) {
      throw StateError('면적 범위와 통근 시간을 확인해 주세요.');
    }
    await api.confirmHome(
      {
        'housing_types': [kind],
        'max_deposit': number(1) * 10000,
        'rent_limit_won': number(2) * 10000,
        'min_area_m2': number(3),
        'max_area_m2': number(4),
      },
      {
        'destination_name': station,
        'destination': {'longitude': p.first, 'latitude': p.last},
        'max_commute_minutes': number(5),
      },
    );
    state = await api.refresh();
  }

  Future<void> signals() async {
    final text = fields[6].text.trim();
    final words = text
        .split(',')
        .map((s) => s.trim())
        .where((s) => s.isNotEmpty)
        .toSet()
        .toList();
    if (words.isEmpty || words.length > 20 || words.any((w) => w.length > 32)) {
      throw StateError('각 키워드를 32자 이내로 적어 주세요.');
    }
    final evidence = await api.message(text);
    state = await api.action('CONFIRM_SIGNALS', {
      'lifestyle_keywords': words,
      'evidence_message_ids': [evidence['user_message']['message_id']],
    });
  }

  Widget options(
    Map<String, dynamic> options,
    String current,
    ValueChanged<String> change,
  ) => Wrap(
    spacing: 6,
    children: [
      for (final k in options.keys)
        ChoiceChip(
          label: Text(options[k]),
          selected: current == k,
          onSelected: busy ? null : (_) => setState(() => change(k)),
        ),
    ],
  );

  List<Widget> content() {
    final budget = state['personal_budget']?['calculated_rent_limit_won'];
    final market = state['market'];
    final inferred = state['classification']?['inferred_lifestyle_type'];
    final types = {for (final type in LifeType.values) type.name: type.label};
    final plan = state['preparation_plan'];
    return [
      if (step == 0) ...[
        Text(
          api.lab
              ? '가상 회원으로 실습합니다. 예시 금액만 입력하세요.'
              : '로그인한 브라우저에서 새 설계와 대화를 만듭니다.',
        ),
        button('회원 추천 시작', () async {
          state = await api.start();
        }),
      ],
      if (step == 1) ...[
        const Text('월 실수령액과 월세를 뺀 생활비, 저축 목표를 알려 주세요. 지원금은 매월인지 한 번인지 적어 주세요.'),
        input(0, '예산 이야기'),
        button('조건 추출하기', sendFinance),
        if (reply.isNotEmpty) Text(reply),
        for (final entry in finance.entries)
          Text('${_labels[entry.key]}   ${money(entry.value)}'),
        if (_labels.keys.take(3).every(finance.containsKey) &&
            !reply.endsWith('?'))
          button('이 금액으로 계산하기', () async {
            if (finance.containsKey('one_time_support_won') &&
                !finance.containsKey('assets')) {
              throw StateError('일회 지원을 더할 기존 자산을 입력해 주세요.');
            }
            await api.confirmFinance(finance);
            state = await api.refresh();
          }),
      ],
      if (step == 2) ...[
        Text('계산한 월세 한도   ${money(budget)}'),
        if (market == null || market['comparison_status'] == null) ...[
          if (market != null) const Text('비교할 거래가 부족해요. 범위를 다시 선택해 주세요.'),
          options(_housing, kind, (v) => kind = v),
          options(
            {for (final name in _stations.keys) name: name},
            station,
            (v) => station = v,
          ),
          input(1, '보증금 상한 (만 원)'),
          input(2, '희망 월세 (만 원)'),
          input(3, '최소 면적 (㎡)'),
          input(4, '최대 면적 (㎡)'),
          input(5, '통근 시간 (분)'),
          button('조건 저장하고 시세 비교', home),
        ],
        if (market != null) ...[
          Text(
            '${_housing[kind]} · $station ${fields[5].text}분 이내 · ${market['sample_count']}건\n월세 중앙값   ${money(market['monthly_rent_q2_won'])}',
          ),
          if (market['scope_status'] != 'COMPLETE')
            Text(
              api.lab
                  ? '신규 계약 중 과거 월세 60만 원 이하 거래가 있던 일부 필지의 참고값이에요. 경로를 모르는 집은 뺐어요. 이 결과만으로 예산이 충분한지는 알 수 없어요.'
                  : '통근 경로를 확인한 일부 거래의 참고값이에요. 미확인 거래는 제외했어요.',
            ),
          if (budget != null && market['monthly_rent_q2_won'] != null)
            Text(
              '계산한 한도에서 표본 중앙값을 뺀 금액   ${money(budget - market['monthly_rent_q2_won'])}',
            ),
          if (market['comparison_status'] == 'SHORT')
            const Text('월세 한도가 비교 표본 중앙값보다 낮아요. 더 저렴한 거래도 있을 수 있어요.'),
        ],
        for (final choice in state['budget_choices'] ?? [])
          button(_choices[choice]!, () async {
            state = await api.action('CHOOSE_BUDGET_RESPONSE', {
              'budget_choice': choice,
            });
            if (choice == 'ADD_SUPPORT') reply = '지원 금액과 주기를 알려 주세요.';
          }),
        if (plan != null)
          Text(
            '초기 필요 자금 부족분   ${money(plan['initial_funding_shortfall_won'])}',
          ),
        if (allowed('CONFIRM_HOUSING'))
          button('주거 조건 확정', () async {
            state = await api.action('CONFIRM_HOUSING');
          }),
      ],
      if (step == 3) ...[
        const Text('중요한 순서대로 세 항목을 눌러 주세요. 50% · 30% · 20%가 적용돼요.'),
        Wrap(
          spacing: 8,
          children: [
            for (final k in _kinds.keys)
              FilterChip(
                label: Text(
                  '${order.contains(k) ? order.indexOf(k) + 1 : ""} ${_kinds[k]}',
                ),
                selected: order.contains(k),
                onSelected: busy
                    ? null
                    : (v) => setState(() {
                        if (v) {
                          order.add(k);
                        } else {
                          order.remove(k);
                        }
                      }),
              ),
          ],
        ),
        if (!revisionSaved)
          CheckboxListTile(
            value: overrun,
            onChanged: busy ? null : (v) => setState(() => overrun = v!),
            title: const Text('예산이 초과돼도 이 조건으로 진행할게요 (선택)'),
          ),
        if (order.length == 3)
          button('설계와 우선순위 확정', () async {
            if (!revisionSaved) {
              await api.revision(overrun);
              revisionSaved = true;
            }
            state = await api.action('SET_PRIORITY', {'priority_order': order});
          }),
      ],
      if (step == 4) ...[
        input(6, '생활 키워드 (쉼표로 구분)'),
        button('생활 습관 확인', signals),
      ],
      if (step == 5) ...[
        Text(
          '월세 한도 ${money(budget)} · 희망 ${fields[2].text}만 원\n${_housing[kind]} · 보증금 ${fields[1].text}만 원 이하 · ${fields[3].text}~${fields[4].text}㎡\n$station ${fields[5].text}분 이내',
        ),
        Text(order.map((k) => _kinds[k]).join(' → ')),
        Text(state['lifestyle_keywords'].join(' · ')),
        button('입력 내용 확정', () async {
          state = await api.action('CONFIRM_INPUTS');
        }),
      ],
      if (allowed('CLASSIFY'))
        button('생활 유형 분석', () async {
          state = await api.action('CLASSIFY');
        }),
      if (allowed('CONFIRM_LIFESTYLE')) ...[
        Text(
          '제안 유형   ${types[inferred]}\n${state['classification']['rationale']}',
        ),
        options(types, selected ?? inferred, (v) => selected = v),
        if ((selected ?? inferred) != inferred) input(7, '유형을 바꾼 이유'),
        button('생활 유형 확정', () async {
          final type = selected ?? inferred;
          if (type != inferred && fields[7].text.trim().isEmpty) {
            throw StateError('변경 이유를 적어 주세요.');
          }
          state = await api.action('CONFIRM_LIFESTYLE', {
            'final_lifestyle_type': type,
            if (type != inferred) 'override_description': fields[7].text.trim(),
          });
        }),
      ],
      if (step == 7) ...[
        Text(
          '${types[state['final_lifestyle_type']]} · ${order.map((k) => _kinds[k]).join(" → ")}',
        ),
        if (result.isEmpty)
          button('추천 결과 보기', () async {
            result = await api.results();
          }),
        for (final list in result['lists'] ?? [])
          if (list['list_type'] == 'DEFAULT')
            for (final row in list['items'])
              Text(
                "${row['total_rank']}위  ${row['dong_name']}  ${row['score']}점",
              ),
        if (result.isNotEmpty &&
            !(result['lists'] as List).any(
              (l) => l['list_type'] == 'DEFAULT' && l['items'].isNotEmpty,
            ))
          const Text('표시할 추천 동네가 없어요.'),
        for (final row in result['low_cost_list'] ?? [])
          Text(
            "저렴한 지역 ${row['rank']}위 · ${row['admin_dong_id']} · ${money(row['monthly_rent_q2_won'])}",
          ),
      ],
    ];
  }

  @override
  Widget build(BuildContext context) => Material(
    child: SafeArea(
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 640),
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(20),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (api.lab) const Text('로컬 실습 · 가상 인증 / 실제 시세 표본 / 예시 분류와 추천'),
                const SizedBox(height: 12),
                Text(
                  '${step == 0 ? "" : "$step / 7   "}${_titles[step]}',
                  style: Theme.of(context).textTheme.headlineSmall,
                ),
                const SizedBox(height: 12),
                LinearProgressIndicator(value: busy ? null : step / 7),
                if (error.isNotEmpty)
                  Text(
                    error,
                    style: TextStyle(
                      color: Theme.of(context).colorScheme.error,
                    ),
                  ),
                for (final w in content())
                  Padding(padding: const EdgeInsets.only(top: 12), child: w),
                if (step > 0)
                  TextButton(
                    onPressed: busy
                        ? null
                        : () => setState(() {
                            api.clear();
                            state = {};
                            finance = {};
                            result = {};
                            order.clear();
                            selected = null;
                            revisionSaved = overrun = false;
                            error = reply = '';
                            for (final field in fields) {
                              field.clear();
                            }
                          }),
                    child: const Text('처음부터 다시 시작'),
                  ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}
