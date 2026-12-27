/// 1234567 → "1,234,567"
String formatNumber(num value) {
  final negative = value < 0;
  final digits = value.abs().round().toString();
  final buffer = StringBuffer();
  for (var i = 0; i < digits.length; i++) {
    if (i > 0 && (digits.length - i) % 3 == 0) buffer.write(',');
    buffer.write(digits[i]);
  }
  return '${negative ? '-' : ''}$buffer';
}

/// 원 → "1,000만 원". 값이 없으면 "미확인"(0원과 다르다).
String formatManwon(int? won) {
  if (won == null) return '미확인';
  return '${manwonText(won)}만 원';
}

/// 원 → 만 원 단위 숫자 글자. 605000 → "60.5"
String manwonText(int won) {
  if (won % 10000 == 0) return formatNumber(won ~/ 10000);
  final sign = won < 0 ? '-' : '';
  final abs = won.abs();
  final decimals = (abs % 10000)
      .toString()
      .padLeft(4, '0')
      .replaceFirst(RegExp(r'0+$'), '');
  return '$sign${formatNumber(abs ~/ 10000)}.$decimals';
}

/// "1,000"이나 "60.5"(만 원)를 원으로 바꾼다. 숫자가 아니면 null.
int? parseManwon(String raw) {
  final text = raw.replaceAll(RegExp(r'[,\s]|만?원$'), '');
  if (!RegExp(r'^\d+(\.\d+)?$').hasMatch(text)) return null;
  final value = double.parse(text);
  if (value > 10000000) return null;
  return (value * 10000).round();
}

/// 마지막 한글 글자의 받침 번호. 한글이 없거나 받침이 없으면 0.
int _finalConsonant(String text) {
  final letters = text.replaceAll(RegExp('[^가-힣]'), '');
  return letters.isEmpty
      ? 0
      : (letters.codeUnitAt(letters.length - 1) - 0xAC00) % 28;
}

bool endsWithConsonant(String text) => _finalConsonant(text) > 0;

/// '월세' → '월세를', '보증금' → '보증금을'
String withObject(String word) => '$word${endsWithConsonant(word) ? '을' : '를'}';

/// '강남역' → '강남역으로', '빌라' → '빌라로'. 받침 ㄹ도 '로'를 쓴다.
String withDirection(String word) =>
    '$word${const [0, 8].contains(_finalConsonant(word)) ? '로' : '으로'}';

/// 2027-01-01
String formatDate(DateTime date) =>
    '${date.year}-${'${date.month}'.padLeft(2, '0')}-${'${date.day}'.padLeft(2, '0')}';
