import 'package:material_ui/material_ui.dart';

import '../../app/life_type_look.dart';
import '../../app/theme.dart';
import '../../data/models/answers.dart';
import '../../data/models/conditions.dart';
import '../../data/models/life_type.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import 'life_type_dialog.dart';
import 'recommend_chat_controller.dart';

/// 대화에서 읽은 생활유형 제안. 사용자가 맞다고 해야 비중에 반영한다.
class LifeTypeCard extends StatelessWidget {
  const LifeTypeCard({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    if (chat.lifePostponed) {
      return Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 8,
        children: [
          const KoText('생활유형은 나중에 확인할게요.', style: smallMuted),
          TextButton(
            onPressed: () => showLifeTypeDialog(context, chat),
            child: const Text('생활유형 보기'),
          ),
        ],
      );
    }
    final type = chat.shownLifeType;
    final confirmed = chat.answers.lifeType != null;
    final reading = chat.lifeReading;
    final byHand = confirmed && chat.lifePickedByHand;
    final evidence = type != null
        ? reading.evidenceOf(type)
        : [for (final candidate in reading.candidates) ...candidate.evidence];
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
            kicker: '대화로 살펴본 나의 생활 선호 · 예시',
            title:
                type?.label ??
                (reading.isMixed ? '여러 생활 선호가 함께 보여요' : '생활유형은 아직 정하지 않았어요'),
            subtitle:
                type?.subtitle ??
                reading.candidates.map((c) => c.type.label).join(' · '),
            message: type == null
                ? (reading.isMixed
                      ? '한 유형으로 단정하지 않고 함께 살펴볼게요.'
                      : '알려 주신 선호가 더 모이면 함께 정리할 수 있어요.')
                : byHand
                ? '직접 고른 유형이에요.'
                : '지금 대화에서 읽은 제안이에요.',
            status: confirmed
                ? '내가 확인함'
                : type == null && !reading.isMixed
                ? '아직 미정'
                : '확인 필요',
            confirmed: confirmed,
            types: type != null
                ? [type]
                : [for (final c in reading.candidates.take(2)) c.type],
          ),
          Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (type != null)
                  KoText(type.description)
                else if (!reading.isMixed)
                  const KoText(
                    '시설이나 취미를 말하지 않았다고 균형형·휴식형으로 정하지 않아요. 유형을 건너뛰어도 동네 추천은 계속할 수 있어요.',
                  ),
                if (byHand)
                  const KoText(
                    '대화 분석으로 확정한 결과가 아니라 직접 선택한 생활유형이에요.',
                    style: smallMuted,
                  )
                else
                  LifeEvidenceList(evidence: evidence, limit: 2),
                if (chat.lifeSourcesChanged)
                  KoText(
                    confirmed
                        ? '조건이 바뀌었어요. 정해 둔 유형은 그대로 두었으니 맞는지 봐 주세요.'
                        : '생활 선호가 바뀌어 새로 정리했어요. 다시 확인해 주세요.',
                    style: warningText,
                  ),
                const SizedBox(height: 14),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    if (type != null && !confirmed)
                      FilledButton.tonal(
                        onPressed: () => applyLifeType(context, chat, type),
                        child: const Text('이 유형이 맞아요'),
                      ),
                    OutlinedButton(
                      onPressed: () => showLifeTypeDialog(context, chat),
                      child: Text(
                        type != null
                            ? '이유 자세히 보기·고치기'
                            : reading.isMixed
                            ? '자세히 보고 고르기'
                            : '생활 선호 알려 주기',
                      ),
                    ),
                    OutlinedButton(
                      onPressed: chat.postponeLifeType,
                      child: const Text('나중에 보기'),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                KoText(lifeTypeEffect(chat.answers, type), style: smallMuted),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// 유형을 정하거나 빼고, 비중이 어떻게 됐는지 알려 준다.
void applyLifeType(
  BuildContext context,
  RecommendChatController chat,
  LifeType? type, {
  bool byHand = false,
}) {
  final effect = chat.setLifeType(type, byHand: byHand);
  showNotice(context, switch (effect) {
    LifeTypeEffect.same =>
      type == null ? '생활유형을 반영하지 않을게요.' : '생활유형을 정했어요. 비중은 그대로예요.',
    LifeTypeEffect.review => '생활 세부 비중을 맞춰 두었어요. 추천받기를 누르면 반영돼요.',
    LifeTypeEffect.editing => '생활 세부 비중을 바꿨어요. 다시 추천받기를 누르면 결과가 바뀌어요.',
  });
}

/// 이 유형이 추천에 어떻게 쓰이는지 한 줄로 알려 준다.
String lifeTypeEffect(Answers answers, LifeType? type) {
  if (type == null) {
    return '유형은 지금의 생활 선호를 정리한 예시예요. 유형을 정하면 생활 세부 비중에 반영해요.';
  }
  if (type.groups.isEmpty) {
    return '여러 생활을 고르게 보는 유형이라 따로 올리는 분류가 없어요. ‘필요한 시설’에서 고른 것은 그대로 중요하게 봐요.';
  }
  final groups = withObject(type.groups.join(', '));
  if (type != answers.lifeType) {
    return '이 유형으로 정하면 생활 세부 비중에서 $groups ‘중요해요’로 맞춰요. 추천 결과는 추천받기를 누른 뒤에 바뀌어요.';
  }
  return type.groups.every((g) => answers.lifeLevelOf(g) == LifeLevel.high)
      ? '생활 세부 비중에서 $groups ‘중요해요’로 맞춰 두었어요.'
      : '이 유형의 분류를 ‘생활 세부 조절’에서 직접 바꿔 두었어요. 직접 고친 값을 먼저 써요.';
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

  /// 그림을 보여 줄 유형. 비어 있으면 유형 그림 대신 기본 캐릭터를 쓴다.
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

/// 유형을 읽은 근거. 사용자가 한 말을 그대로 보여 준다.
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
            padding: const EdgeInsets.only(top: 9),
            child: KoText(
              '${source.kind.label}\n“${source.text.length > 120 ? '${source.text.substring(0, 120)}…' : source.text}”',
              style: const TextStyle(fontSize: 13.5, height: 1.55),
            ),
          ),
      ],
    );
  }
}
