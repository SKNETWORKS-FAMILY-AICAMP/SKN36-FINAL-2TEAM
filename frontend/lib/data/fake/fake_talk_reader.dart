import '../models/conditions.dart';
import '../repositories.dart';
import 'fake_place_repository.dart';

/// 말한 문장에서 값을 뽑는 간단한 규칙. 실제 서비스에서는 AI가 맡는다.
/// 잘 모르는 값은 추측하지 않고 비워 둔다.
Map<AnswerKey, Object> readAnswer(ChatQuestion question, String text) {
  final none =
      !_digit.hasMatch(text) &&
      RegExp(r'없|안\s*(?:해|하|모아)|못\s*(?:해|하|모아)').hasMatch(text);
  int? moneyOf(String name, String other) =>
      RegExp('$name\\D{0,8}\\d').hasMatch(text)
      ? _namedMoney(text, name) ?? readMoney(text)
      : text.contains(other)
      ? null
      : readMoney(text);

  return switch (question) {
    ChatQuestion.income => {
      // 연봉은 세금을 뗀 한 달 금액이 아니라서 다시 묻는다.
      AnswerKey.income: ?RegExp(r'연봉|1년|일\s*년').hasMatch(text)
          ? null
          : none
          ? 0
          : readMoney(text),
    },
    ChatQuestion.expenses => {AnswerKey.expenses: ?none ? 0 : readMoney(text)},
    ChatQuestion.saving => {AnswerKey.savingGoal: ?none ? 0 : readMoney(text)},
    ChatQuestion.deposit => {
      AnswerKey.deposit: ?none ? 0 : moneyOf('보증금', '월세'),
    },
    ChatQuestion.rent => {AnswerKey.rent: ?moneyOf('월세', '보증금')},
    ChatQuestion.size => {AnswerKey.size: ?_readSize(text)},
    // 출근하는 곳과 시간을 한 번에 말해도 둘 다 알아듣는다.
    ChatQuestion.place || ChatQuestion.commute => {
      AnswerKey.destination: ?placeInSentence(text),
      AnswerKey.commute: ?_readMinutes(text),
    },
    ChatQuestion.housing => {AnswerKey.housing: ?_readHousing(text)},
    ChatQuestion.facilities => {AnswerKey.facilities: ?_readFacilities(text)},
    ChatQuestion.priority => const {},
  };
}

final _digit = RegExp(r'\d');

/// 말로 적은 금액을 원으로 읽는다. '250만 원', '1억 2천만 원', '2,500,000원', '250'.
int? readMoney(String text) {
  final source = text.replaceAll(RegExp(r'[,\s]'), '');
  double size(String? word) => switch (word) {
    '천' => 1000,
    '백' => 100,
    _ => 1,
  };
  double? manwon;
  final big = RegExp(r'(\d+(?:\.\d+)?)억(?:(\d+(?:\.\d+)?)(천|백)?)?')
      .firstMatch(source);
  if (big != null) {
    final rest = big[2] == null ? 0 : double.parse(big[2]!) * size(big[3]);
    manwon = double.parse(big[1]!) * 10000 + rest;
  } else {
    final match = RegExp(r'(\d+(?:\.\d+)?)(천|백)?(?:(\d)백)?(만)?(원)?')
        .firstMatch(source);
    if (match == null) return null;
    manwon =
        double.parse(match[1]!) * size(match[2]) +
        (match[3] == null ? 0 : int.parse(match[3]!) * 100);
    // '만'을 붙이지 않은 큰 수는 원 단위로 적은 것으로 본다.
    if (match[4] == null &&
        (match[5] != null ? manwon >= 1000 : manwon >= 100000)) {
      manwon /= 10000;
    }
  }
  return manwon <= 10000000 ? (manwon * 10000).round() : null;
}

int? _namedMoney(String text, String name) {
  final match = RegExp(
    '$name(?:은|는|이|가|을|를)?\\s*(?:최대\\s*)?'
    r'([\d,.]+\s*(?:억|천|백)?[\d\s천백]*만?\s*원?)',
  ).firstMatch(text);
  return match == null ? null : readMoney(match[1]!);
}

/// 크기는 평이나 ㎡로 말한다. '이하'라고 하지 않으면 가장 작은 크기로 본다.
SizeRange? _readSize(String text) {
  final found = RegExp(
    r'(\d+(?:\.\d+)?)\s*(평|㎡|m2|제곱)?',
    caseSensitive: false,
  ).allMatches(text).toList();
  final unit = found.map((m) => m[2]).nonNulls.lastOrNull ?? '평';
  final values = [
    for (final match in found)
      ((double.parse(match[1]!) *
                      ((match[2] ?? unit) == '평' ? squareMetersPerPyeong : 1)) *
                  10)
              .round() /
          10,
  ].where((value) => value > 0 && value <= 300).toList()..sort();
  if (values.isEmpty) {
    return RegExp(r'상관|아무|없|괜찮|다\s*좋').hasMatch(text) ? SizeRange.any : null;
  }
  if (values.length > 1) return SizeRange(min: values.first, max: values.last);
  return RegExp(r'이하|미만|까지|넘지|작').hasMatch(text)
      ? SizeRange(max: values.single)
      : SizeRange(min: values.single);
}

int? _readMinutes(String text) {
  final hour = RegExp(r'(\d+)\s*시간(?:\s*(\d+)\s*분|\s*(반))?').firstMatch(text);
  final minutes = hour != null
      ? int.parse(hour[1]!) * 60 +
            (hour[3] != null ? 30 : int.parse(hour[2] ?? '0'))
      : int.parse(RegExp(r'(\d+)\s*분').firstMatch(text)?[1] ?? '0');
  return minutes > 0 && minutes <= 300 ? minutes : null;
}

/// 문장 속에서 목록에 있는 곳을 찾는다. '강남'처럼 역을 줄여 말해도 알아듣지만
/// 그 밖에는 짐작하지 않는다.
String? placeInSentence(String text) {
  final sentence = compactPlaceName(text);
  final names = [for (final place in fakePlaces) place.name]
    ..sort((a, b) => b.length.compareTo(a.length));
  for (final name in names) {
    if (sentence.contains(compactPlaceName(name))) return name;
  }
  for (final name in names.where((name) => name.endsWith('역'))) {
    final short = name.substring(0, name.length - 1);
    if (RegExp('$short(?=에|으로|로|쪽|근처|이요|요|이에요|예요|[.,!?]|\$)')
        .hasMatch(sentence)) {
      return name;
    }
  }
  return null;
}

final roomByName = RegExp(r'원룸|투룸|자취방');

/// 원룸은 집 종류가 아니라 크기라서, 원룸이 많은 세 종류를 함께 고른다.
List<String>? _readHousing(String text) {
  final patterns = {
    '오피스텔': RegExp(r'오피스텔|원룸|투룸|자취방'),
    '빌라': RegExp(r'빌라|연립|다세대|원룸|투룸|자취방'),
    '단독·다가구': RegExp(r'단독|다가구|원룸|투룸|자취방'),
    '아파트': RegExp(r'아파트'),
  };
  // '아파트만 아니면'처럼 말하면 그 종류를 빼고 나머지를 고른다.
  final denied = RegExp(
    r'(오피스텔|빌라|연립|다세대|단독|다가구|아파트)(?:만|은|는|이|가)?\s*(?:아니|빼|제외|말고|싫)',
  );
  final not = [for (final match in denied.allMatches(text)) match[0]!];
  final rest = text.replaceAll(denied, ' ');
  bool allowed(String name) => !not.any(patterns[name]!.hasMatch);
  final picked = housingOptions.where((name) => patterns[name]!.hasMatch(rest));
  final any = RegExp(r'상관없|아무\s*(?:집|거)|다\s*(?:괜찮|좋)').hasMatch(rest);
  final chosen = any || (not.isNotEmpty && picked.isEmpty)
      ? housingOptions
      : picked;
  final result = chosen.where(allowed).toList();
  return result.isEmpty ? null : result;
}

List<String>? _readFacilities(String text) {
  final normalized = text
      .replaceAll(RegExp(r'헬스장|요가|필라테스|수영장'), '운동시설')
      .replaceAll(RegExp(r'빨래방|세탁소'), '세탁')
      .replaceAll('독서실', '스터디카페');
  final found = [
    for (final name in facilityOptions)
      if (switch (name) {
        // '동물병원'을 병원으로, '스터디카페'를 카페로 세지 않는다.
        '병원' => normalized.replaceAll('동물병원', '').contains(name),
        '카페' => normalized.replaceAll('스터디카페', '').contains(name),
        _ => normalized.contains(name),
      })
        name,
  ];
  if (found.isNotEmpty) return found;
  return RegExp(r'없|괜찮').hasMatch(text) ? const [] : null;
}

const _counts = {
  '한': 1, '두': 2, '세': 3, '네': 4, '다섯': 5, '여섯': 6, //
  '일곱': 7, '여덟': 8, '아홉': 9, '열': 10, '열두': 12, '열다섯': 15, '스무': 20,
};
const _digits = {
  '일': 1, '이': 2, '삼': 3, '사': 4, '오': 5, //
  '육': 6, '칠': 7, '팔': 8, '구': 9,
};
const _units = {'십': 10, '백': 100, '천': 1000};

/// '한 시간 반', '사십 분', '이백오십만'처럼 우리말로 적은 숫자를 바꾼다.
String digitWords(String text) {
  int number(String word) {
    var sum = 0;
    var now = 0;
    for (final letter in word.split('')) {
      if (_digits[letter] case final digit?) {
        now = digit;
      } else {
        sum += (now == 0 ? 1 : now) * _units[letter]!;
        now = 0;
      }
    }
    return sum + now;
  }

  final words = _counts.keys.toList()
    ..sort((a, b) => b.length.compareTo(a.length));
  return text
      .replaceAllMapped(
        RegExp('(^|[^가-힣]|역|까지)(${words.join('|')})\\s*(시간|평)'),
        (m) {
          final space = RegExp('[가-힣]').hasMatch(m[1]!) ? ' ' : '';
          return '${m[1]}$space${_counts[m[2]]}${m[3]}';
        },
      )
      .replaceAllMapped(RegExp(r'(^|[^가-힣])반\s*시간'), (m) => '${m[1]} 30분')
      .replaceAllMapped(
        RegExp(r'([일이삼사오육칠팔구]?십[일이삼사오육칠팔구]?)\s*(분|평)'),
        (m) => '${number(m[1]!)}${m[2]}',
      )
      .replaceAllMapped(
        RegExp(r'(^|[^가-힣\d])([일이삼사오육칠팔구십백천]*[십백천][일이삼사오육칠팔구십백천]*)\s*만'),
        (m) => '${m[1]}${number(m[2]!)}만',
      );
}
