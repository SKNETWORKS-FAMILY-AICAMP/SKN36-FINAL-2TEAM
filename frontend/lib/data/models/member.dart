/// 로그인한 회원. 로그인 방법은 카카오 하나다(결정 19번, 12-25).
class Member {
  const Member({required this.nickname});
  final String nickname;
}

/// 카카오에서 돌아온 결과. 처음 온 사람은 약관에 동의해야 가입이 끝난다.
enum KakaoVisit { member, newcomer }
