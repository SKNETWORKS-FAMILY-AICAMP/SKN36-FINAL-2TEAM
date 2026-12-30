import '../models/finance.dart';
import '../models/life_type.dart';
import '../repositories.dart';
import 'fake_life_reader.dart';
import 'fake_talk_reader.dart';

/// 정해진 규칙으로 말을 알아듣는 가짜 챗봇.
class FakeChatRepository implements ChatRepository {
  const FakeChatRepository({this.delay = const Duration(milliseconds: 250)});

  final Duration delay;

  @override
  Future<ChatReply> interpret(String raw, TalkContext context) async {
    await Future<void>.delayed(delay);
    final text = digitWords(raw.replaceAll(RegExp(r'\s+'), ' ').trim());
    final active = context.activeQuestions;
    return _outOfTopic(text, active) ??
        _rentTalk(text, context) ??
        _backTalk(text, context) ??
        _answer(text, context);
  }

  ChatReply? _outOfTopic(String text, List<ChatQuestion> asked) {
    if (RegExp(
      r'시스템\s*(?:프롬프트|지시|명령)|프롬프트|(?:지시|명령)(?:사항)?(?:을|를)?\s*(?:무시|잊|보여|알려|출력)',
    ).hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.refused);
    }
    // '통신비랑 인터넷 합쳐 120'은 매물 이야기가 아니라 금액 답이다.
    final amount =
        asked.any(
          const {
            ChatQuestion.income,
            ChatQuestion.expenses,
            ChatQuestion.saving,
          }.contains,
        ) &&
        _digit.hasMatch(text);
    if (!amount && RegExp(r'매물|인터넷|웹\s*검색|검색해').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.unsupportedSearch);
    }
    if (!amount && RegExp(r'계약|법률|정책|지원금|특약|전세사기|신청\s*서류').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.assistantTopic);
    }
    if (RegExp(r'(?:지난|저번|전에|예전)\s*(?:번|에)?\s*(?:추천|조건)').hasMatch(text) &&
        RegExp(r'불러|가져|다시|그대로|보여|으로|대로|쓸|써').hasMatch(text) &&
        !text.contains('말고')) {
      return const ChatReply(intent: ReplyIntent.pastConditions);
    }
    if (RegExp(
      r'(?:반려\s*동물|동물\s*병원|차량|자동차|주유소|교육|자기\s*계발|의료|건강|생활\s*편의|여가|문화|음식점|카페)'
      r'\s*(?:분류|항목|쪽|시설)?(?:은|는|을|를|만)?\s*(?:빼\s*(?:줘|주|고|달)|제외해|안\s*볼래|안\s*봐도)',
    ).hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.excludeLifeCategory);
    }
    return null;
  }

  /// 예산이 부족할 때 고르는 방향.
  ChatReply? _rentTalk(String text, TalkContext context) {
    final level = context.rentLevel;
    final asksRent = context.activeQuestions.contains(ChatQuestion.rent);
    if (!asksRent ||
        _digit.hasMatch(text) ||
        (level != RentLevel.short && level != RentLevel.none)) {
      return null;
    }
    final isShort = level == RentLevel.short;
    if (RegExp(r'다른\s*방법').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.rentOtherWay);
    }
    if (isShort &&
        RegExp(r'저렴|싼|(?:예산|저축).{0,14}(?:유지|그대로|지키)').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.rentCheap);
    }
    // '집 종류를 바꿀게요'는 방향을 고르는 말이 아니라 그 질문으로 돌아가는 말이다.
    if (_changeTalk.hasMatch(text) &&
        _changeWords.values.any((word) => word.hasMatch(text))) {
      return null;
    }
    if (RegExp(r'저축|지출|생활비').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.rentAdjustMoney);
    }
    return isShort && RegExp(r'조건|평수|크기|종류|유형').hasMatch(text)
        ? const ChatReply(intent: ReplyIntent.rentAdjustHome)
        : null;
  }

  /// '이전으로', '통근시간 30분으로 바꿔 줘', '통근이랑 주거 순서 바꿔 줘'처럼 고치는 말.
  ChatReply? _backTalk(String text, TalkContext context) {
    if (context.askingAgain &&
        RegExp(r'^(?:그대로|그냥\s*(?:둘|두|놔)|안\s*바꿀|바꾸지\s*않)').hasMatch(text)) {
      return const ChatReply(intent: ReplyIntent.keep);
    }
    const back = ChatReply(intent: ReplyIntent.back);
    if (_changeTalk.hasMatch(text)) {
      // 우선순위 맞바꾸기('통근이랑 주거 순서 바꿔 줘').
      final parsedAll = readTalk(text, const [
        ChatQuestion.priority,
      ], isChange: true);
      if (parsedAll.prioritySwap != null) {
        return ChatReply(
          intent: ReplyIntent.change,
          target: ChatQuestion.priority,
          prioritySwap: parsedAll.prioritySwap,
          unsupportedFactors: parsedAll.unsupportedFactors,
        );
      }

      ChatQuestion? target;
      var first = text.length;
      for (final MapEntry(key: question, value: word) in _changeWords.entries) {
        final at = text.indexOf(word);
        if (at >= 0 && at < first) {
          first = at;
          target = question;
        }
      }
      final cleaned = newValueText(text);
      if (target == null && placeInSentence(cleaned) != null) {
        target = ChatQuestion.place;
      }
      if (target != null) {
        // 같은 문장에서 고칠 새 값을 함께 말했으면 그 값만 뽑는다.
        final parsed = readTalk(text, [target], isChange: true);
        final fallback = parsed.values.isEmpty
            ? readTalk(cleaned, [target])
            : parsed;
        final onlyTargetValues = <AnswerKey, Object>{
          for (final key in target.keys) key: ?fallback.values[key],
        };
        return ChatReply(
          intent: ReplyIntent.change,
          target: target,
          values: onlyTargetValues.isNotEmpty
              ? onlyTargetValues
              : fallback.values,
          priorities: fallback.priorities,
          lastPriority: fallback.lastPriority,
          priorityTie: fallback.priorityTie,
          prioritySwap: fallback.prioritySwap,
          unsupportedFactors: parsed.unsupportedFactors,
          saidRoomByName:
              target == ChatQuestion.housing && roomByName.hasMatch(text),
        );
      }
      if (RegExp(r'지역|동네|나이').hasMatch(text)) {
        return const ChatReply(intent: ReplyIntent.changeLater);
      }
      return text.length > 20 ? null : back;
    }
    return text.length <= 20 &&
            RegExp(
              r'이전\s*(?:으로|질문|단계)|앞\s*질문|뒤로\s*(?:가|갈|돌)|^(?:다시\s*)?돌아(?:가|갈)|되돌',
            ).hasMatch(text)
        ? back
        : null;
  }

  ChatReply _answer(String text, TalkContext context) {
    final active = context.activeQuestions;
    final parsed = readTalk(text, active);
    final hasExtracted =
        parsed.values.isNotEmpty ||
        parsed.hasAnyPriority ||
        parsed.ambiguousAnswer;

    if (!hasExtracted) {
      if (!_digit.hasMatch(text)) {
        if (RegExp(r'말하고\s*싶지|말하기\s*싫').hasMatch(text)) {
          return ChatReply(
            intent: ReplyIntent.declined,
            unsupportedFactors: parsed.unsupportedFactors,
          );
        }
        if (RegExp(r'모르|건너|나중에|패스|정해지지|정하지\s*(?:않|못)|(?:안|못)\s*정|미정')
            .hasMatch(text)) {
          return ChatReply(
            intent: ReplyIntent.skip,
            unsupportedFactors: parsed.unsupportedFactors,
          );
        }
      }
    }

    return ChatReply(
      target: context.question,
      values: parsed.values,
      priorities: parsed.priorities,
      lastPriority: parsed.lastPriority,
      priorityTie: parsed.priorityTie,
      prioritySwap: parsed.prioritySwap,
      unsupportedFactors: parsed.unsupportedFactors,
      ambiguousAnswer: parsed.ambiguousAnswer,
      saidRoomByName: parsed.saidRoomByName,
    );
  }

  @override
  Future<LifeReading> readLifeType(List<LifeSource> sources) async {
    await Future<void>.delayed(delay);
    return readLife(sources);
  }
}

final _digit = RegExp(r'\d');
final _changeTalk = RegExp(r'바꾸|바꿀|바꿔|바꿨으면|변경|고칠|고치|수정|잘못\s*(?:말|골|입력|적|눌)');
final _changeWords = {
  ChatQuestion.priority: RegExp(r'우선\s*순위|순서|1\s*순위|2\s*순위|3\s*순위'),
  ChatQuestion.income: RegExp(r'수입|월급|실수령|급여'),
  ChatQuestion.expenses: RegExp(r'지출|생활비|나가는\s*돈|쓰는\s*돈'),
  ChatQuestion.saving: RegExp(r'저축|적금'),
  ChatQuestion.deposit: RegExp(r'보증금'),
  ChatQuestion.housing: RegExp(r'집\s*종류|집을|원룸|투룸|오피스텔|빌라|아파트|단독|다가구'),
  ChatQuestion.commute: RegExp(r'통근\s*시간|통근|\d+\s*분'),
  ChatQuestion.place: RegExp(r'(?<!지)역|출근하는|출근지|회사|직장'),
  ChatQuestion.size: RegExp(r'평수|크기|면적|\d+\s*평|㎡'),
  ChatQuestion.rent: RegExp(r'월세|예산|금액'),
  ChatQuestion.facilities: RegExp(
    r'시설|헬스장|요가|필라테스|빨래방|독서실|스터디카페|서점|학원|병원|약국|마트|세탁|편의점|쇼핑|음식점|카페|주유소',
  ),
};

/// '강남역 말고 여의도역으로'처럼 말하면 바꾸기 전의 값은 빼고 새 값만 남긴다.
String newValueText(String text) {
  final left = text
      .replaceAll(RegExp(r'아까\s*(?:말한|적은)?\s*'), ' ')
      .replaceAllMapped(
        RegExp(r'(보증금|월세|통근\s*시간|생활비|월급|수입|저축)(?:은|는|을|를|만)?\s*'),
        (m) => '${m[1]} ',
      )
      .replaceAll(RegExp(r'\S+(?:을|를|에서|\s*말고)(?=\s)'), ' ')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();
  return left.isEmpty ? text : left;
}
