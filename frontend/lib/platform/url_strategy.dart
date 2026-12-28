import 'package:flutter_web_plugins/url_strategy.dart' as web;

/// 웹 주소에서 `#`을 뺀다(예: /chat/recommend). 앱에서는 아무 일도 하지 않는다.
void configureUrlStrategy() => web.usePathUrlStrategy();
