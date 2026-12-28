import 'package:flutter/widgets.dart';

/// 한글을 낱말 중간에서 끊지 않는 글자 위젯.
///
/// Flutter에는 CSS의 `word-break: keep-all`이 없어서, 낱말 안 글자 사이에
/// 보이지 않는 이음 문자를 넣는다. 화면 읽기에는 원래 문장을 준다.
class KoText extends StatelessWidget {
  const KoText(this.data, {super.key, this.style, this.textAlign});

  final String data;
  final TextStyle? style;
  final TextAlign? textAlign;

  @override
  Widget build(BuildContext context) => Text(
    keepWords(data),
    semanticsLabel: data,
    style: style,
    textAlign: textAlign,
  );
}

final _betweenLetters = RegExp(r'(?<=[^\s·/~])(?=[^\s·/~])', unicode: true);

String keepWords(String text) => text.replaceAll(_betweenLetters, '\u2060');
