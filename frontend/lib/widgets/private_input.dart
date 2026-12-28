/// 전화번호, 주민등록번호, 자세한 주소, 이름으로 보이는 글을 찾는다.
/// 이런 글은 서버로 보내지 않고 대화에도 남기지 않는다. 모든 경우를 찾지는 못한다.
bool looksPrivate(String text) =>
    _phone.hasMatch(text) ||
    _residentNumber.hasMatch(text) ||
    _roadAddress.hasMatch(text) ||
    _lotAddress.hasMatch(text) ||
    _name.hasMatch(text);

final _phone = RegExp(r'01[016789][ -]?\d{3,4}[ -]?\d{4}');
final _residentNumber = RegExp(r'\d{6}[ -]?[1-4]\d{6}');

// "테헤란로 123"은 막고 "월세로 60", "강남역으로 30분"은 막지 않는다.
final _roadAddress = RegExp(
  r'[가-힣]{2,}(?<!월세|전세|보증금|으)(?:로|길)\s?\d+(?:-\d+)?(?!\d|\s*(?:만|분|억|원|정도|개월|시간))',
);
final _lotAddress = RegExp(r'[가-힣]+동\s?\d+-\d+');
final _name = RegExp(r'제?\s*이름은');

/// 계약과 서류 이야기에서는 계좌번호 같은 긴 번호도 막는다.
/// 추천 대화는 금액을 숫자로 길게 적기도 해서 [looksPrivate]만 쓴다.
bool looksPrivatePaper(String text) =>
    looksPrivate(text) ||
    _numberLabel.hasMatch(text) ||
    _longNumber.hasMatch(text.replaceAll(_date, ''));

final _date = RegExp(r'20\d{2}[-. ]\s?\d{1,2}[-. ]\s?\d{1,2}');
final _longNumber = RegExp(r'(?:\d[ -]?){7,}');
final _numberLabel = RegExp(r'(?:주민(?:등록)?|계좌)번호\s*[:는]');
