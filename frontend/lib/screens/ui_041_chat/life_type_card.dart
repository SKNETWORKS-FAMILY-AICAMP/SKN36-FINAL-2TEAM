import 'package:material_ui/material_ui.dart';

import '../../app/life_type_look.dart';
import '../../app/theme.dart';
import '../../data/models/life_type.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import 'life_type_dialog.dart';
import 'recommend_chat_controller.dart';

/// 확인 카드를 마친 뒤 보여 주는 단일 생활유형 확인 카드.
/// 사용자가 '이 유형으로 추천받기'로 확인하기 전에는 추천을 계산하지 않는다.
class LifeTypeCard extends StatelessWidget {
  const LifeTypeCard({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final type = chat.shownLifeType;
    final reading = chat.lifeReading;
    final byHand = chat.answers.lifeType != null && chat.lifePickedByHand;
    final matchesReading = type != null && reading.type == type;
    final evidence = matchesReading ? reading.evidence : const <LifeEvidence>[];

    return Container(
      clipBehavior: Clip.antiAlias,
      decoration: BoxDecoration(
        color: AppColors.paper,
        border: Border.all(color: AppColors.line),
        borderRadius: BorderRadius.circular(17),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          LifeTypeBanner(
            kicker: '대화로 살펴본 나의 생활유형',
            title: type?.label ?? '가까운 생활유형을 직접 골라 주세요',
            subtitle: type?.subtitle ?? '10가지 생활유형',
            message: type == null
                ? '말씀만으로는 한 가지 유형으로 단정하지 않았어요.'
                : byHand
                ? '직접 고른 유형이에요.'
                : type.motto,
            status: type == null
                ? '직접 선택 필요'
                : chat.answers.lifeType != null
                ? '내가 확인함'
                : '확인 필요',
            confirmed: chat.answers.lifeType != null,
            types: [?type],
          ),
          Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (type != null)
                  KoText(type.description)
                else
                  const KoText(
                    '비어 있는 정보를 임의로 짐작하지 않고 10가지 생활유형을 모두 준비했어요. ‘다른 유형 보기’를 눌러 가장 가까운 생활 모습을 골라 주세요.',
                  ),
                if (byHand && !matchesReading)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: KoText('직접 선택한 생활유형이에요.', style: smallMuted),
                  )
                else if (evidence.isNotEmpty)
                  LifeEvidenceList(evidence: evidence, limit: 2),
                if (chat.lifeSourcesChanged)
                  const Padding(
                    padding: EdgeInsets.only(top: 8),
                    child: KoText(
                      '조건이 바뀌었어요. 이 유형이 맞는지 확인해 주세요.',
                      style: warningText,
                    ),
                  ),
                const SizedBox(height: 16),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (type != null)
                      FilledButton(
                        onPressed: () => chat.confirmLifeTypeAndRecommend(type),
                        child: const Text('이 유형으로 추천받기'),
                      ),
                    OutlinedButton(
                      onPressed: () => showLifeTypeDialog(
                        context,
                        chat,
                        initialShowAll: type == null,
                      ),
                      child: const Text('다른 유형 보기'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// 생활유형 창에서 다른 유형으로 바꿨을 때 적용하고 안내한다.
void applyLifeType(
  BuildContext context,
  RecommendChatController chat,
  LifeType type, {
  bool byHand = false,
}) {
  final effect = chat.setLifeType(type, byHand: byHand);
  switch (effect) {
    case LifeTypeEffect.same:
      break;
    case LifeTypeEffect.review:
      showNotice(
        context,
        '${type.label} 유형으로 골랐어요. ‘이 유형으로 추천받기’를 누르면 추천을 계산해요.',
      );
    case LifeTypeEffect.editing:
      showNotice(
        context,
        '${type.label} 유형으로 바꿨어요. 추천을 다시 받아야 새 유형의 가중치가 반영돼요.',
      );
  }
}

/// 유형 이름과 그림을 나란히 놓은 띠.
class LifeTypeBanner extends StatelessWidget {
  const LifeTypeBanner({
    super.key,
    required this.title,
    required this.subtitle,
    required this.message,
    required this.types,
    this.kicker,
    this.status,
    this.confirmed = false,
  });

  final String title;
  final String subtitle;
  final String message;

  /// 그림을 보여 줄 유형. 비어 있으면 기본 캐릭터를 쓴다.
  final List<LifeType> types;
  final String? kicker;
  final String? status;
  final bool confirmed;

  @override
  Widget build(BuildContext context) {
    final images = types.isEmpty
        ? const ['assets/images/danji_map.webp', 'assets/images/hanji.webp']
        : [for (final type in types) type.image];
    final copy = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (kicker case final text?) KoText(text, style: smallMuted),
        const SizedBox(height: 6),
        CardTitle(title),
        if (subtitle.isNotEmpty) ...[
          const SizedBox(height: 5),
          KoText(
            subtitle,
            style: TextStyle(
              fontSize: 15.5,
              fontWeight: FontWeight.w700,
              color: types.firstOrNull?.inkColor ?? AppColors.deepGreen,
            ),
          ),
        ],
        const SizedBox(height: 6),
        KoText(message, style: const TextStyle(fontSize: 13.5, height: 1.55)),
        if (status case final text?) ...[
          const SizedBox(height: 10),
          StatusTag(text, waiting: !confirmed),
        ],
      ],
    );
    final scene = Row(
      children: [
        for (final image in images)
          Expanded(
            child: Image.asset(
              image,
              height: 170,
              fit: BoxFit.contain,
              excludeFromSemantics: true,
            ),
          ),
      ],
    );
    return ColoredBox(
      color: types.firstOrNull?.tint ?? AppColors.notice,
      child: LayoutBuilder(
        builder: (context, constraints) => constraints.maxWidth < 480
            ? Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [copy, const SizedBox(height: 8), scene],
                ),
              )
            : Padding(
                padding: const EdgeInsets.fromLTRB(22, 16, 12, 16),
                child: Row(
                  children: [
                    Expanded(flex: 10, child: copy),
                    Expanded(flex: 11, child: scene),
                  ],
                ),
              ),
      ),
    );
  }
}

/// 유형을 읽은 근거. 사용자가 한 말을 왼쪽 선과 함께 그대로 보여 준다.
class LifeEvidenceList extends StatelessWidget {
  const LifeEvidenceList({super.key, required this.evidence, this.limit = 3});
  final List<LifeEvidence> evidence;
  final int limit;

  @override
  Widget build(BuildContext context) {
    final byKind = {for (final item in evidence) item.source.kind: item.source};
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final source in byKind.values.take(limit))
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: DecoratedBox(
              decoration: const BoxDecoration(
                border: Border(
                  left: BorderSide(color: AppColors.green, width: 3),
                ),
              ),
              child: Padding(
                padding: const EdgeInsets.only(left: 10),
                child: KoText(
                  '${source.kind.label}\n“${source.text.length > 120 ? '${source.text.substring(0, 120)}…' : source.text}”',
                  style: const TextStyle(fontSize: 13.5, height: 1.55),
                ),
              ),
            ),
          ),
      ],
    );
  }
}
