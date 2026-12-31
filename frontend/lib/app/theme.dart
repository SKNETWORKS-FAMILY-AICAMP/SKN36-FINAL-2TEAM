import 'package:material_ui/material_ui.dart';

/// 목업 v8.40의 색.
abstract final class AppColors {
  static const green = Color(0xFF047857);
  static const deepGreen = Color(0xFF08683D);
  static const ink = Color(0xFF102D20);
  static const closeInk = Color(0xFF2B4033);
  static const text = Color(0xFF33463B);
  static const muted = Color(0xFF5B6B62);
  static const paper = Color(0xFFFFFEFA);
  static const cream = Color(0xFFFAF8EF);
  static const side = Color(0xFFF8FAF5);
  static const soft = Color(0xFFE2EFDA);
  static const rule = Color(0xFFBACDB8);
  static const buttonBorder = Color(0xFF8AAE97);
  static const line = Color(0xFFD6E2D1);
  static const track = Color(0xFFE6EDE6);
  static const softBar = Color(0xFFA9C8AC);
  static const disabled = Color(0xFF9AA79E);

  /// 창 뒤 배경 막(#183B28 31%). 4K 성능을 위해 흐림 효과는 쓰지 않는다.
  static const dialogBarrier = Color(0x4F183B28);

  // 말풍선, 카드처럼 넓은 면에 까는 옅은 색.
  static const example = Color(0xFFF2F3E7);
  static const callout = Color(0xFFFDFAEE);
  static const calloutShadow = Color(0x2945533B);
  static const card = Color(0xFFFCFDF9);
  static const userBubble = Color(0xFFDFEED8);
  static const selectedCard = Color(0xFFF3F8EF);
  static const suggestion = Color(0xFFEFF5EA);
  static const chatBackground = [
    Color(0xFFFFFCF5),
    Color(0xFFFAFAF1),
    Color(0xFFF1F6EB),
  ];
  static const notice = Color(0xFFEFF4EA);
  static const switchTrack = Color(0xFFE6EEE1);
  static const statusWait = Color(0xFFFFF0DB);
  static const statusWaitText = Color(0xFF8A4815);

  /// 카카오가 정한 로그인 버튼 색. 다른 곳에는 쓰지 않는다.
  static const kakao = Color(0xFFFEE500);
  static const kakaoText = Color(0xFF191919);

  static const warmRay = Color(0xFFF3B43F);
  static const accent = Color(0xFFF59E20);
  static const warning = Color(0xFFB45309);
  static const error = Color(0xFFB42318);

  // 넓은 화면 왼쪽 메뉴(추천·도우미·마이페이지 공통).
  static const railBorder = Color(0xFFAFC3AD);
  static const railTitle = Color(0xFF0F2A1D);
  static const mypageRailTitle = Color(0xFF133E28);
  static const railRule = Color(0xFFA8C3A0);
  static const railBottomRule = Color(0xFFB9CDB5);
  static const railBottomText = Color(0xFF195D35);
  static const railShadow = Color(0xFFD9E8D2);
  static const railRay = Color(0xFFF2A91D);
  static const railScope = Color(0xFF195C38);
  static const railNote = Color(0xFF536356);
  static const railProgressText = Color(0xFF405947);
  static const railProgressTrack = Color(0xFFD8E5D2);
  static const railMenuText = Color(0xFF2C4A35);
  static const railMenuHover = Color(0xFFEAF3E4);
  static const railMenuSelected = Color(0xFFDCEBD8);
  static const railMenuSelectedText = Color(0xFF0F5B33);
  static const mypageRailLine = Color(0xFFC7D6C1);
  static const mypageMenuSelectedText = Color(0xFF135F38);
  static const mypageBadge = Color(0xFFC64B13);
  static const recentHeading = Color(0xFF5C7260);
  static const recentMeta = Color(0xFF62765F);
  static const recentPin = Color(0xFF6B806B);
  static const recentThumb = Color(0xFFB9CBB4);
  static const recentHoverFill = Color(0x0D047857);
  static const recentSelectedFill = Color(0x14047857);
}

/// 화면 폭 기준. 화면 배치는 이 값으로만 나눈다.
abstract final class Breakpoints {
  /// 이보다 좁으면 아래 메뉴와 한 줄 배치를 쓴다.
  static const mobile = 760.0;

  /// 이보다 좁으면 위쪽 메뉴의 글자와 간격을 줄인다.
  static const compactHeader = 1000.0;

  /// 이보다 넓으면 추천 챗봇을 안내·대화·내 조건 세 열로 놓는다.
  static const wide = 1200.0;
}

ThemeData buildAppTheme() {
  const fontFamily = 'Pretendard';
  final scheme = ColorScheme.fromSeed(
    seedColor: AppColors.green,
    primary: AppColors.green,
    onPrimary: Colors.white,
    surface: AppColors.paper,
    onSurface: AppColors.text,
    error: AppColors.error,
  );
  final buttonShape = RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(4),
  );
  const buttonText = TextStyle(
    fontFamily: fontFamily,
    fontSize: 15,
    fontWeight: FontWeight.w700,
  );
  OutlineInputBorder inputBorder(Color color, [double width = 1]) =>
      OutlineInputBorder(
        borderRadius: BorderRadius.circular(4),
        borderSide: BorderSide(color: color, width: width),
      );

  return ThemeData(
    colorScheme: scheme,
    fontFamily: fontFamily,
    scaffoldBackgroundColor: AppColors.paper,
    dividerTheme: const DividerThemeData(
      color: AppColors.rule,
      thickness: 1,
      space: 1,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(48, 46),
        shape: buttonShape,
        textStyle: buttonText,
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(48, 44),
        foregroundColor: AppColors.ink,
        side: const BorderSide(color: AppColors.buttonBorder),
        shape: buttonShape,
        textStyle: buttonText,
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        minimumSize: const Size(44, 40),
        padding: const EdgeInsets.symmetric(horizontal: 8),
        foregroundColor: AppColors.deepGreen,
        shape: buttonShape,
        textStyle: buttonText.copyWith(fontSize: 14),
      ),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: SegmentedButton.styleFrom(
        shape: buttonShape,
        side: const BorderSide(color: AppColors.buttonBorder),
        selectedBackgroundColor: AppColors.soft,
        selectedForegroundColor: AppColors.deepGreen,
        textStyle: buttonText.copyWith(fontSize: 14),
      ),
    ),
    inputDecorationTheme: InputDecorationThemeData(
      filled: true,
      fillColor: AppColors.paper,
      contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
      hintStyle: const TextStyle(color: AppColors.muted),
      enabledBorder: inputBorder(AppColors.rule),
      border: inputBorder(AppColors.rule),
      focusedBorder: inputBorder(AppColors.green, 2),
      errorBorder: inputBorder(AppColors.error),
      focusedErrorBorder: inputBorder(AppColors.error, 2),
      errorMaxLines: 3,
      helperMaxLines: 3,
    ),
    chipTheme: ChipThemeData(
      backgroundColor: AppColors.paper,
      selectedColor: AppColors.soft,
      disabledColor: AppColors.side,
      showCheckmark: false,
      checkmarkColor: AppColors.green,
      side: const BorderSide(color: AppColors.buttonBorder),
      shape: buttonShape,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      labelStyle: const TextStyle(
        fontFamily: fontFamily,
        fontSize: 14,
        fontWeight: FontWeight.w600,
        color: AppColors.text,
      ),
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: AppColors.paper,
      barrierColor: AppColors.dialogBarrier,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(22)),
    ),
    snackBarTheme: const SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: AppColors.ink,
      contentTextStyle: TextStyle(
        fontFamily: fontFamily,
        fontSize: 14,
        color: Colors.white,
      ),
    ),
  );
}
