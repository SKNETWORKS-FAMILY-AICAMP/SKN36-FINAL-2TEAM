import 'dart:js_interop';

const canPrint = true;

/// [html] 한 장을 보이지 않는 틀에 넣고 브라우저의 인쇄 창을 연다.
/// 인쇄 창에서 'PDF로 저장'을 고르면 파일이 된다. 화면(캔버스)을 그대로
/// 인쇄하면 보이는 만큼만 그림으로 나와서 문서를 따로 만든다.
void printPage(String html) {
  _document.getElementById(_frameId)?.remove();
  final frame = _document.createElement('iframe') as _Frame
    ..id = _frameId
    ..srcdoc = html;
  frame.setAttribute(
    'style',
    'position:fixed;right:0;bottom:0;width:0;height:0;border:0;',
  );
  frame.addEventListener(
    'load',
    (JSAny _) {
      frame.contentWindow
        ..focus()
        ..print();
    }.toJS,
  );
  _document.body.appendChild(frame);
}

const _frameId = 'print-page';

@JS('document')
external _Document get _document;

extension type _Document(JSObject _) implements JSObject {
  external _Element createElement(String name);
  external _Element? getElementById(String id);
  external _Element get body;
}

extension type _Element(JSObject _) implements JSObject {
  external set id(String value);
  external void setAttribute(String name, String value);
  external void addEventListener(String type, JSFunction listener);
  external void appendChild(_Element child);
  external void remove();
}

extension type _Frame(JSObject _) implements _Element {
  external set srcdoc(String value);
  external _Window get contentWindow;
}

extension type _Window(JSObject _) implements JSObject {
  external void focus();
  external void print();
}
