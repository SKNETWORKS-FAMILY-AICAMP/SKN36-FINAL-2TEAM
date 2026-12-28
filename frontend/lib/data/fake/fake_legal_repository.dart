import '../models/contract.dart';
import '../models/legal.dart';
import '../repositories.dart';
import 'fake_assistant_data.dart';

/// 질문에 든 낱말로 미리 써 둔 답을 고른다. 실제로는 서버가 자료를 검색한다.
class FakeLegalRepository implements LegalRepository {
  const FakeLegalRepository(this._data);
  final FakeAssistantData _data;

  @override
  Future<List<LegalTopic>> topics() async {
    final json = await _data.load();
    return [for (final item in json['legal'] as List) _topic(item)];
  }

  @override
  Future<List<LegalOffice>> offices() async {
    final json = await _data.load();
    return [
      for (final [name, help, url] in json['offices'] as List)
        LegalOffice(name as String, help as String, url as String),
    ];
  }

  @override
  Future<LegalAnswer?> ask(String question) async {
    final json = await _data.load();
    for (final item in json['legal'] as List) {
      if (!RegExp(item['match'] as String).hasMatch(question)) continue;
      return LegalAnswer(
        topic: _topic(item),
        answer: item['answer'] as String,
        checkFirst: item['first'] as String,
        grounds: readGrounds(item['ground'], json),
        cases: readPairs(item['cases']),
        todo: List<String>.from(item['todo'] as List),
        papers: List<String>.from(item['proof'] as List),
      );
    }
    return null;
  }

  LegalTopic _topic(dynamic item) =>
      LegalTopic(item['short'] as String, item['question'] as String);
}

List<LawGround> readGrounds(Object? rows, Map<String, dynamic> json) => [
  for (final [law as String, article as String, text as String]
      in rows! as List)
    LawGround(
      law: law,
      article: article,
      text: text,
      effectiveOn: json['lawDates'][law] as String?,
      url: json['lawDates'][law] == null
          ? null
          : 'https://www.law.go.kr/법령/${law.replaceAll(' ', '')}/${article.split(' ').first}',
    ),
];

/// 예시 계약서 다섯 장. 파일을 받거나 읽지 않는다.
class FakeContractRepository implements ContractRepository {
  const FakeContractRepository(
    this._data, {
    this._delay = const Duration(milliseconds: 600),
    this._now = DateTime.now,
  });
  final FakeAssistantData _data;
  final Duration _delay;
  final DateTime Function() _now;

  @override
  Future<MaskCheck> checkMask(SampleContract sample) async {
    await Future<void>.delayed(_delay);
    return switch (sample) {
      SampleContract.blurry => const MaskCheck(result: MaskResult.unreadable),
      SampleContract.numbersLeft => const MaskCheck(
        result: MaskResult.numbersLeft,
        covered: _covered,
        found: [
          MaskSpot(1, .42, .47, .46, kind: '계좌번호'),
          MaskSpot(2, .24, .88, .4, kind: '전화번호'),
        ],
      ),
      SampleContract.nameLike => MaskCheck(
        result: MaskResult.needsAnswer,
        covered: _covered,
        found: const [
          MaskSpot(1, .3, .66, .34, kind: '이름'),
          MaskSpot(2, .24, .3, .46, kind: '상세주소'),
        ],
        answerBy: _now().add(const Duration(hours: 1)),
      ),
      SampleContract.masked || SampleContract.hardAmount => const MaskCheck(
        result: MaskResult.passed,
        covered: _covered,
      ),
    };
  }

  @override
  Future<ContractRead> read(SampleContract sample) async {
    await Future<void>.delayed(_delay);
    final isHard = sample == SampleContract.hardAmount;
    return ContractRead(
      deposit: isHard
          ? const ReadMoney(
              raw: '금 일천만 원정(₩1,000,000)',
              choices: [10000000, 1000000],
            )
          : const ReadMoney(
              raw: '금 일천만 원정(₩1O,000,000)',
              won: 10000000,
              changed: ['1O,000,000'],
              isConfirmedTwice: true,
            ),
      rent: isHard
          ? const ReadMoney(raw: '')
          : const ReadMoney(raw: '금 6O만 원정', won: 600000, changed: ['6O만']),
      startText: '2027년 1월 1일',
      endText: '2028년 12월 31일',
      start: DateTime(2027),
      end: DateTime(2028, 12, 31),
    );
  }

  @override
  Future<List<ContractClause>> clauses(SampleContract sample) async {
    final json = await _data.load();
    return [
      for (final item in json['clauses'] as List)
        ContractClause(
          title: item['title'] as String,
          text: item['text'] as String,
          explain: item['explain'] as String,
          caution: item['caution'] as String,
          standard: item['standard'] as String,
          comparison: item['comparison'] as String,
          grounds: readGrounds(item['ground'], json),
        ),
    ];
  }

  @override
  Future<void> delete() async {}
}

const _covered = [
  MaskSpot(1, .34, .13, .42),
  MaskSpot(1, .52, .27, .3),
  MaskSpot(2, .24, .56, .42),
  MaskSpot(2, .74, .56, .14),
  MaskSpot(2, .24, .66, .32),
  MaskSpot(2, .24, .8, .42),
  MaskSpot(2, .74, .8, .14),
];
