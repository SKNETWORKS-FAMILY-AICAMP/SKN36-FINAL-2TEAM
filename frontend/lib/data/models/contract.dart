/// 계약서 확인을 체험하는 예시 파일. 실제 파일을 올리게 되면 없앤다.
enum SampleContract {
  masked('다 가린 예시'),
  numbersLeft('번호가 남은 예시'),
  nameLike('이름처럼 보이는 예시'),
  hardAmount('금액이 다르게 읽힌 예시'),
  blurry('흐려서 못 읽은 예시');

  const SampleContract(this.label);
  final String label;
}

enum MaskResult {
  /// 덜 가린 곳이 보이지 않는다.
  passed,

  /// 번호가 남아 파일을 바로 지웠다.
  numbersLeft,

  /// 이름이나 주소처럼 보이는 글자가 있어 사용자가 고른다.
  needsAnswer,

  /// 글자를 읽지 못해 파일을 바로 지웠다.
  unreadable,
}

/// 가렸거나 덜 가린 자리. 위치는 쪽의 크기를 1로 본 값이고,
/// 찾은 글자 자체는 서버도 보내지 않는다(결정 25번).
class MaskSpot {
  const MaskSpot(this.page, this.x, this.y, this.width, {this.kind = ''});
  final int page;
  final double x;
  final double y;
  final double width;

  /// 덜 가린 곳이면 '계좌번호' 같은 종류.
  final String kind;

  String get place =>
      '$page쪽 ${y < .34
          ? '위쪽'
          : y < .67
          ? '가운데'
          : '아래쪽'}';
}

class MaskCheck {
  const MaskCheck({
    required this.result,
    this.covered = const [],
    this.found = const [],
    this.answerBy,
  });
  final MaskResult result;
  final List<MaskSpot> covered;
  final List<MaskSpot> found;

  /// [MaskResult.needsAnswer]일 때 이때까지 고르지 않으면 파일을 지운다.
  final DateTime? answerBy;
}

/// 계약서에서 읽은 금액.
class ReadMoney {
  const ReadMoney({
    required this.raw,
    this.won,
    this.choices = const [],
    this.changed = const [],
    this.isConfirmedTwice = false,
  });

  /// 읽은 글자 그대로. 비어 있으면 읽지 못한 것이다.
  final String raw;
  final int? won;

  /// 한글 금액과 숫자 금액이 다를 때 고를 값.
  final List<int> choices;

  /// 숫자와 닮은 글자를 숫자로 바꾼 부분. [raw]에서 표시해 보여 준다.
  final List<String> changed;

  /// 한글과 숫자로 두 번 적힌 금액이 같은지.
  final bool isConfirmedTwice;
}

class ContractRead {
  const ContractRead({
    required this.deposit,
    required this.rent,
    required this.startText,
    required this.endText,
    required this.start,
    required this.end,
  });
  final ReadMoney deposit;
  final ReadMoney rent;
  final String startText;
  final String endText;
  final DateTime? start;
  final DateTime? end;
}

/// 사용자가 확인한 계약 내용.
class ContractTerms {
  const ContractTerms({
    required this.depositWon,
    required this.rentWon,
    required this.start,
    required this.end,
  });
  final int depositWon;
  final int rentWon;
  final DateTime start;
  final DateTime end;
}
