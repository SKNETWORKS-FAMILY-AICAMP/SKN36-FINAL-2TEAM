import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import '../app/theme.dart';
import '../platform/print_page.dart';
import 'app_dialog.dart';
import 'ko_text.dart';

/// A4 세로 한 장(210×297mm)의 화면 크기.
const a4Width = 794.0;

/// A4 한 장을 미리 보는 창. 창이 종이보다 좁으면 줄여서 다 보여 준다.
Future<void> showA4Dialog(
  BuildContext context, {
  required String title,
  required Widget page,
  required String Function() html,
  String? notice,
  List<Widget> Function(BuildContext context)? actions,
}) => showDialog<void>(
  context: context,
  builder: (context) => Dialog(
    insetPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 16),
    clipBehavior: Clip.antiAlias,
    child: ConstrainedBox(
      constraints: const BoxConstraints(maxWidth: 940),
      child: _A4View(
        title: title,
        page: page,
        html: html,
        notice: notice,
        actions: actions?.call(context) ?? const [],
      ),
    ),
  ),
);

class _A4View extends StatefulWidget {
  const _A4View({
    required this.title,
    required this.page,
    required this.html,
    required this.notice,
    required this.actions,
  });
  final String title;
  final Widget page;
  final String Function() html;

  /// 종이 위에 보여 주는 안내. 인쇄물에는 들어가지 않는다.
  final String? notice;
  final List<Widget> actions;

  @override
  State<_A4View> createState() => _A4ViewState();
}

class _A4ViewState extends State<_A4View> {
  bool _isLarge = false;

  void _print() {
    if (canPrint) {
      printPage(widget.html());
    } else {
      showInfoDialog(
        context,
        title: '앱에서는 아직 저장할 수 없어요',
        message: 'PDF 저장과 출력은 웹에서 할 수 있어요. 앱에도 준비하고 있어요.',
      );
    }
  }

  @override
  Widget build(BuildContext context) => Column(
    mainAxisSize: MainAxisSize.min,
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(20, 10, 8, 10),
        child: Row(
          children: [
            Expanded(
              child: Wrap(
                spacing: 8,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  Semantics(
                    header: true,
                    child: KoText(
                      widget.title,
                      style: const TextStyle(
                        fontSize: 18,
                        fontWeight: FontWeight.w800,
                        color: AppColors.ink,
                      ),
                    ),
                  ),
                  const Text(
                    'A4 한 장',
                    style: TextStyle(fontSize: 13, color: AppColors.muted),
                  ),
                  ...widget.actions,
                  FilledButton(
                    onPressed: _print,
                    child: const Text('PDF 저장 · 출력'),
                  ),
                ],
              ),
            ),
            IconButton(
              onPressed: () => Navigator.pop(context),
              icon: const Icon(Icons.close),
              tooltip: '창 닫기',
            ),
          ],
        ),
      ),
      if (widget.notice case final notice?)
        Container(
          color: AppColors.notice,
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 9),
          child: KoText(notice, style: const TextStyle(fontSize: 13.5)),
        ),
      Flexible(
        child: ColoredBox(
          color: AppColors.soft,
          child: LayoutBuilder(
            builder: (context, box) {
              final paper = Container(
                width: a4Width,
                constraints: const BoxConstraints(minHeight: 1123),
                padding: const EdgeInsets.fromLTRB(50, 38, 50, 32),
                decoration: const BoxDecoration(
                  color: Colors.white,
                  boxShadow: [
                    BoxShadow(
                      color: AppColors.calloutShadow,
                      blurRadius: 24,
                      offset: Offset(0, 8),
                    ),
                  ],
                ),
                child: widget.page,
              );
              final isNarrow = box.maxWidth < a4Width + 40;
              return Stack(
                children: [
                  SingleChildScrollView(
                    padding: const EdgeInsets.all(20),
                    child: !isNarrow
                        ? Center(child: paper)
                        : _isLarge
                        ? SingleChildScrollView(
                            scrollDirection: Axis.horizontal,
                            child: paper,
                          )
                        : FittedBox(fit: BoxFit.fitWidth, child: paper),
                  ),
                  if (isNarrow)
                    Positioned(
                      right: 12,
                      bottom: 12,
                      child: FilledButton.tonal(
                        onPressed: () => setState(() => _isLarge = !_isLarge),
                        child: Text(_isLarge ? '전체 보기' : '크게 보기'),
                      ),
                    ),
                ],
              );
            },
          ),
        ),
      ),
    ],
  );
}

String escapeHtml(String text) => const HtmlEscape().convert(text);

/// 인쇄할 문서 한 장. [title]은 PDF로 저장할 때 파일 이름이 된다.
String a4Html({required String title, required String body}) =>
    '''
<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>${escapeHtml(title)}</title><style>
@page{size:A4;margin:0}
*{box-sizing:border-box;margin:0;padding:0}
body{width:794px;min-height:1120px;padding:38px 50px 32px;font:12.5px/1.5 Pretendard,"Malgun Gothic",sans-serif;color:#22382A;word-break:keep-all;-webkit-print-color-adjust:exact;print-color-adjust:exact}
header{display:flex;justify-content:space-between;align-items:center;padding-bottom:10px;border-bottom:2px solid #047857}
header b{font-size:22px;color:#133E28}header b i{font-style:normal;color:#047857}header p{font-size:11px;text-align:right;color:#56695A}
h1{margin-top:13px;font-size:27px;line-height:1.3;color:#133E28}h2{margin:13px 0 5px;font-size:14.5px;color:#135F38}
small{font-size:11px;font-weight:400;color:#56695A}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:7px 16px}.box{padding:10px 14px;background:#F3F7EE;border-radius:8px}
.grid div>span,td small,th small{display:block;font-size:11px;color:#56695A}.mark div{padding-left:10px;border-left:3px solid #9DC3A6}
table{width:100%;border-collapse:collapse;table-layout:fixed}th,td{padding:6px 14px 6px 0;border-bottom:1px solid #DCE6D7;text-align:left;vertical-align:top}
tr>:first-child{width:104px;font-size:12px;color:#45604B}thead th{font-size:17px;color:#133E28}td strong{font-size:13.5px}.score{font-size:25px;line-height:1.15;color:#047857}
.bar{display:grid;grid-template-columns:34px 1fr 20px;gap:6px;align-items:center;font-size:11px}.bar i{height:6px;border-radius:3px;background:#E8EEE4;overflow:hidden}.bar b{display:block;height:100%;background:#6FAE84}
li{list-style:none;padding:6px 0;border-bottom:1px solid #DCE6D7}
footer{margin-top:14px;padding-top:9px;border-top:1px solid #DCE6D7;font-size:10.5px;color:#56695A}
</style></head><body><header><b>본가<i>탈출</i></b></header>$body</body></html>
''';
