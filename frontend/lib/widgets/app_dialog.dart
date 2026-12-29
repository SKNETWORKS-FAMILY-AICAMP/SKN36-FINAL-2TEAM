import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import 'ko_text.dart';

/// 앱의 모든 창. 제목 줄의 닫기 단추와 바깥 누르기, Esc로 닫을 수 있다.
/// 창 안에서 내용을 바꿔 보는 창은 [keepsHeight]로 높이를 고정해 버튼 자리가 움직이지 않게 한다.
Future<T?> showAppDialog<T>(
  BuildContext context, {
  required String title,
  required List<Widget> children,
  List<Widget> Function(BuildContext context)? actions,
  double maxWidth = 520,
  bool keepsHeight = false,
}) => showDialog<T>(
  context: context,
  builder: (context) => Dialog(
    insetPadding: const EdgeInsets.symmetric(horizontal: 18, vertical: 24),
    child: ConstrainedBox(
      constraints: BoxConstraints(
        maxWidth: maxWidth,
        minHeight: keepsHeight ? double.infinity : 0,
      ),
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(22, 14, 22, 22),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Semantics(
                    header: true,
                    child: KoText(
                      title,
                      style: const TextStyle(
                        fontSize: 20,
                        height: 1.35,
                        fontWeight: FontWeight.w800,
                        color: AppColors.ink,
                      ),
                    ),
                  ),
                ),
                IconButton(
                  onPressed: () => Navigator.pop(context),
                  icon: const Icon(Icons.close),
                  tooltip: '창 닫기',
                ),
              ],
            ),
            const SizedBox(height: 8),
            ...children,
            if (actions != null) ...[
              const SizedBox(height: 20),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 8,
                children: actions(context),
              ),
            ],
          ],
        ),
      ),
    ),
  ),
);

/// 읽고 닫기만 하는 안내 창.
Future<void> showInfoDialog(
  BuildContext context, {
  required String title,
  required String message,
}) => showAppDialog<void>(
  context,
  title: title,
  children: [KoText(message, style: dialogText)],
  actions: (context) => [
    FilledButton(
      onPressed: () => Navigator.pop(context),
      child: const Text('확인했어요'),
    ),
  ],
);

/// 할지 말지 묻는 창. 창을 그냥 닫으면 false다.
Future<bool> confirmDialog(
  BuildContext context, {
  required String title,
  required String message,
  required String confirm,
  String cancel = '취소',
}) async =>
    await showAppDialog<bool>(
      context,
      title: title,
      children: [KoText(message, style: dialogText)],
      actions: (context) => [
        OutlinedButton(
          onPressed: () => Navigator.pop(context, false),
          child: Text(cancel),
        ),
        FilledButton(
          onPressed: () => Navigator.pop(context, true),
          child: Text(confirm),
        ),
      ],
    ) ??
    false;

const dialogText = TextStyle(fontSize: 15, height: 1.65);

/// 잠깐 나오는 알림. 대화 입력 칸과 보내기 단추를 가리지 않게 그 위에 띄운다.
void showNotice(BuildContext context, String message) {
  final width = MediaQuery.sizeOf(context).width;
  final side = width > 560 ? (width - 520) / 2 : 16.0;
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(
      SnackBar(
        content: KoText(message),
        margin: EdgeInsets.fromLTRB(side, 0, side, 124),
      ),
    );
}
