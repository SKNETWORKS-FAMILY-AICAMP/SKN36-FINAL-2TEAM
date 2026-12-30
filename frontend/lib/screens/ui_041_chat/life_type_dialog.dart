import 'dart:math' as math;

import 'package:material_ui/material_ui.dart';

import '../../app/life_type_look.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/life_type.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/private_input.dart';
import 'life_type_card.dart';
import 'recommend_chat_controller.dart';

/// 목업 v8.40에 맞춘 생활유형 창(번호 1~9).
/// 웹은 폭 최대 920 · 높이 min(650, 화면 높이의 90%), 휴대폰은 양옆 10 · 화면 높이의 89%.
Future<void> showLifeTypeDialog(
  BuildContext context,
  RecommendChatController chat, {
  bool initialShowAll = false,
}) => showDialog<void>(
  context: context,
  barrierColor: AppColors.dialogBarrier,
  builder: (context) =>
      _LifeTypeDialog(chat: chat, initialShowAll: initialShowAll),
);

class _LifeTypeDialog extends StatefulWidget {
  const _LifeTypeDialog({required this.chat, required this.initialShowAll});
  final RecommendChatController chat;
  final bool initialShowAll;

  @override
  State<_LifeTypeDialog> createState() => _LifeTypeDialogState();
}

class _LifeTypeDialogState extends State<_LifeTypeDialog> {
  late bool _showsAll =
      widget.initialShowAll || widget.chat.shownLifeType == null;
  LifeType? _preview;

  RecommendChatController get chat => widget.chat;

  void _look(LifeType type) => setState(() {
    _preview = type;
    _showsAll = false;
  });

  @override
  Widget build(BuildContext context) {
    final screen = MediaQuery.sizeOf(context);
    final isMobile = screen.width < Breakpoints.mobile;
    final dialogHeight = isMobile
        ? screen.height * 0.89
        : math.min(650.0, screen.height * 0.90);

    return Dialog(
      insetPadding: EdgeInsets.symmetric(
        horizontal: isMobile ? 10 : 18,
        vertical: isMobile ? 14 : 20,
      ),
      clipBehavior: Clip.antiAlias,
      child: SizedBox(
        width: 920,
        height: dialogHeight,
        child: ListenableBuilder(
          listenable: chat,
          builder: (context, _) => Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _Header(
                showsAll: _showsAll,
                isMobile: isMobile,
                onSelectTab: (all) => setState(() {
                  _showsAll = all;
                  _preview = null;
                }),
              ),
              const Divider(height: 1),
              Expanded(
                child: _showsAll
                    ? _GalleryBody(
                        selected: chat.shownLifeType,
                        isMobile: isMobile,
                        onTap: _look,
                      )
                    : _SingleTypeBody(
                        chat: chat,
                        preview: _preview,
                        isMobile: isMobile,
                        onShowAll: () => setState(() => _showsAll = true),
                      ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Header extends StatelessWidget {
  const _Header({
    required this.showsAll,
    required this.isMobile,
    required this.onSelectTab,
  });

  final bool showsAll;
  final bool isMobile;
  final ValueChanged<bool> onSelectTab;

  @override
  Widget build(BuildContext context) => Padding(
    padding: EdgeInsets.fromLTRB(isMobile ? 16 : 24, 10, 10, 0),
    child: Row(
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        Flexible(
          child: Wrap(
            spacing: isMobile ? 12 : 20,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Semantics(
                header: true,
                child: const Text(
                  '나의 생활유형',
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.w800,
                    color: AppColors.ink,
                  ),
                ),
              ),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _UnderlineTab(
                    label: '내 결과와 이유',
                    selected: !showsAll,
                    onTap: () => onSelectTab(false),
                  ),
                  const SizedBox(width: 14),
                  _UnderlineTab(
                    label: '유형 10종',
                    selected: showsAll,
                    onTap: () => onSelectTab(true),
                  ),
                ],
              ),
            ],
          ),
        ),
        const Spacer(),
        const DialogCloseButton(),
      ],
    ),
  );
}

class _UnderlineTab extends StatelessWidget {
  const _UnderlineTab({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: InkWell(
      onTap: onTap,
      child: Container(
        constraints: const BoxConstraints(minHeight: 44),
        alignment: Alignment.center,
        padding: const EdgeInsets.symmetric(horizontal: 4),
        decoration: BoxDecoration(
          border: Border(
            bottom: BorderSide(
              color: selected ? AppColors.green : Colors.transparent,
              width: 3,
            ),
          ),
        ),
        child: Text(
          label,
          style: TextStyle(
            fontSize: 14.5,
            fontWeight: selected ? FontWeight.w800 : FontWeight.w600,
            color: selected ? AppColors.deepGreen : AppColors.muted,
          ),
        ),
      ),
    ),
  );
}

/// 유형 10종: 웹은 5칸 × 2줄로 한 화면에 모두 보이고, 낮은 화면·큰 글자·휴대폰에서는 스크롤된다.
class _GalleryBody extends StatelessWidget {
  const _GalleryBody({
    required this.selected,
    required this.isMobile,
    required this.onTap,
  });

  final LifeType? selected;
  final bool isMobile;
  final ValueChanged<LifeType> onTap;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) {
      final horizontal = isMobile ? 14.0 : 24.0;
      final columns = isMobile ? 2 : 5;
      const gap = 10.0;
      final innerWidth = box.maxWidth - horizontal * 2;
      final tileWidth = (innerWidth - gap * (columns - 1)) / columns;
      final textScale = MediaQuery.textScalerOf(context).scale(1);
      // 웹 기본 화면(650 높이)에서 2줄이 스크롤 없이 다 들어오도록 높이를 맞춘다.
      final targetTileHeight = isMobile
          ? 148.0
          : math.max(
              198.0 * textScale.clamp(1.0, 1.15),
              (box.maxHeight - 108) / 2,
            );

      return SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(horizontal, 14, horizontal, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const KoText(
              '카드를 눌러 살펴보세요. ‘이 유형으로 결정’을 누르기 전에는 지금 유형이 바뀌지 않아요.',
              style: smallMuted,
            ),
            const SizedBox(height: 12),
            Wrap(
              spacing: gap,
              runSpacing: gap,
              children: [
                for (final type in lifeTypeGalleryOrder)
                  SizedBox(
                    width: tileWidth,
                    height: targetTileHeight,
                    child: _CroppedTypeCard(
                      type: type,
                      selected: type == selected,
                      isMobile: isMobile,
                      onTap: () => onTap(type),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            const KoText('수입·직업·나이는 유형 근거로 쓰지 않아요.', style: smallMuted),
          ],
        ),
      );
    },
  );
}

/// 목업 v8.40의 --x, --y, --w 비율대로 캐릭터를 크게 잘라 채우고 언덕 배경과 왼쪽 아래 이름을 얹는 카드.
class _CroppedTypeCard extends StatelessWidget {
  const _CroppedTypeCard({
    required this.type,
    required this.selected,
    required this.isMobile,
    required this.onTap,
  });

  final LifeType type;
  final bool selected;
  final bool isMobile;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true,
    selected: selected,
    child: Material(
      color: type.tint,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(10),
        side: BorderSide(
          color: selected ? AppColors.green : AppColors.line,
          width: selected ? 2 : 1,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Expanded(
              child: LayoutBuilder(
                builder: (context, artBox) {
                  final crop = type.faceCrop;
                  final face = artBox.maxHeight * (isMobile ? 0.54 : 0.52);
                  final imgSize = 960.0 / crop.w * face;
                  final left = artBox.maxWidth * 0.5 - crop.x / crop.w * face;
                  final top = artBox.maxHeight * 0.47 - crop.y / crop.w * face;
                  return Stack(
                    fit: StackFit.expand,
                    clipBehavior: Clip.hardEdge,
                    children: [
                      Positioned(
                        left: 0,
                        right: 0,
                        bottom: -4,
                        child: Opacity(
                          opacity: 0.55,
                          child: Image.asset(
                            'assets/images/life_hill.webp',
                            fit: BoxFit.cover,
                            excludeFromSemantics: true,
                          ),
                        ),
                      ),
                      Positioned(
                        left: left,
                        top: top,
                        width: imgSize,
                        height: imgSize,
                        child: Image.asset(
                          type.image,
                          fit: BoxFit.contain,
                          excludeFromSemantics: true,
                        ),
                      ),
                    ],
                  );
                },
              ),
            ),
            DecoratedBox(
              decoration: BoxDecoration(
                color: AppColors.paper.withValues(alpha: 0.86),
                border: const Border(top: BorderSide(color: AppColors.line)),
              ),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(10, 7, 8, 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    KoText(
                      type.label,
                      style: const TextStyle(
                        fontSize: 14.5,
                        height: 1.25,
                        fontWeight: FontWeight.w800,
                        color: AppColors.ink,
                      ),
                    ),
                    const SizedBox(height: 1),
                    KoText(
                      type.subtitle,
                      style: TextStyle(
                        fontSize: 12.5,
                        height: 1.25,
                        fontWeight: FontWeight.w600,
                        color: type.inkColor,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    ),
  );
}

/// 유형 하나 보기: 넓은 배너 + 아래 2열(설명·근거 / 함께 살펴볼 시설) + 한 줄 덧붙이기 칸.
class _SingleTypeBody extends StatelessWidget {
  const _SingleTypeBody({
    required this.chat,
    required this.preview,
    required this.isMobile,
    required this.onShowAll,
  });

  final RecommendChatController chat;
  final LifeType? preview;
  final bool isMobile;
  final VoidCallback onShowAll;

  @override
  Widget build(BuildContext context) {
    final type = preview ?? chat.shownLifeType;
    final horizontal = isMobile ? 16.0 : 24.0;
    if (type == null) {
      return SingleChildScrollView(
        padding: EdgeInsets.all(horizontal),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const LifeTypeBanner(
              title: '아직 생활유형을 정하지 않았어요',
              subtitle: '',
              message: '비어 있는 정보를 임의로 짐작하지 않아요. 10가지 유형 가운데 가까운 것을 골라 주세요.',
              types: [],
            ),
            const SizedBox(height: 12),
            Align(
              alignment: Alignment.centerLeft,
              child: OutlinedButton(
                onPressed: onShowAll,
                child: const Text('유형 10종 둘러보기'),
              ),
            ),
            const SizedBox(height: 18),
            _NoteForm(chat: chat),
          ],
        ),
      );
    }

    final confirmed = type == chat.answers.lifeType;
    final previewing = preview != null && !confirmed;
    final reading = chat.lifeReading;
    final evidence = reading.type == type
        ? reading.evidence
        : const <LifeEvidence>[];
    final emphasized = type.emphasizedGroups;

    final leftColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _Heading(previewing ? '이 유형을 살펴보고 있어요' : '왜 이렇게 읽었나요?'),
        const SizedBox(height: 6),
        KoText(type.description),
        if (previewing)
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: KoText(
              '마음에 들면 ‘이 유형으로 결정’을 눌러 주세요. 누르기 전에는 지금 유형이 바뀌지 않아요.',
              style: smallMuted,
            ),
          )
        else if (evidence.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 6),
            child: KoText(
              '현재 대화에는 이 유형을 제안할 근거가 없어요. 직접 선택한 선호로만 표시해요.',
              style: smallMuted,
            ),
          )
        else
          LifeEvidenceList(evidence: evidence),
      ],
    );

    final rightColumn = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const _Heading('함께 살펴볼 생활시설'),
        const SizedBox(height: 6),
        KoText(
          [
            for (final name in type.facilities)
              name == facilityWithoutData ? '$name(자료 준비 중)' : name,
          ].join(' · '),
        ),
        if (emphasized.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 6),
            child: KoText(
              '중점 분류(30% 이상): ${emphasized.join(', ')}',
              style: smallMuted,
            ),
          ),
        if (type == LifeType.leisure)
          const Padding(
            padding: EdgeInsets.only(top: 4),
            child: KoText(
              '쇼핑은 자료 준비 중이에요. 없는 자료를 0점으로 계산하지 않고 오락시설에 비중을 모아 계산해요.',
              style: smallMuted,
            ),
          ),
        if (type == LifeType.vehicle)
          const Padding(
            padding: EdgeInsets.only(top: 4),
            child: KoText(
              '시설 목록에서는 주유소를 참고할 수 있어요. 실제 주차 가능 여부나 자동차 경로를 제공하는 기능은 아니에요.',
              style: smallMuted,
            ),
          ),
      ],
    );

    return SingleChildScrollView(
      padding: EdgeInsets.fromLTRB(horizontal, 16, horizontal, 18),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _WideSingleBanner(
            type: type,
            confirmed: confirmed,
            isMobile: isMobile,
            actions: [
              if (!confirmed)
                FilledButton(
                  onPressed: () {
                    applyLifeType(context, chat, type, byHand: previewing);
                    Navigator.pop(context);
                  },
                  child: const Text('이 유형으로 결정'),
                ),
              OutlinedButton(
                onPressed: onShowAll,
                child: const Text('다른 유형 보기'),
              ),
            ],
          ),
          const SizedBox(height: 18),
          if (isMobile) ...[
            leftColumn,
            const SizedBox(height: 16),
            rightColumn,
          ] else
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(flex: 6, child: leftColumn),
                const SizedBox(width: 24),
                Expanded(flex: 5, child: rightColumn),
              ],
            ),
          const SizedBox(height: 18),
          const Divider(height: 1),
          const SizedBox(height: 14),
          _NoteForm(chat: chat),
        ],
      ),
    );
  }
}

class _WideSingleBanner extends StatelessWidget {
  const _WideSingleBanner({
    required this.type,
    required this.confirmed,
    required this.isMobile,
    required this.actions,
  });

  final LifeType type;
  final bool confirmed;
  final bool isMobile;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) => Container(
    clipBehavior: Clip.antiAlias,
    decoration: BoxDecoration(
      color: type.tint,
      border: Border.all(color: AppColors.line),
      borderRadius: BorderRadius.circular(12),
    ),
    child: Stack(
      children: [
        Positioned(
          left: 0,
          right: 0,
          bottom: -8,
          child: Opacity(
            opacity: 0.5,
            child: Image.asset(
              'assets/images/life_hill.webp',
              fit: BoxFit.cover,
              excludeFromSemantics: true,
            ),
          ),
        ),
        Padding(
          padding: EdgeInsets.fromLTRB(
            isMobile ? 16 : 24,
            16,
            isMobile ? 16 : 20,
            16,
          ),
          child: isMobile
              ? Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _copy(),
                    const SizedBox(height: 10),
                    Center(
                      child: Image.asset(
                        type.image,
                        height: 150,
                        fit: BoxFit.contain,
                        excludeFromSemantics: true,
                      ),
                    ),
                  ],
                )
              : Row(
                  children: [
                    Expanded(flex: 6, child: _copy()),
                    const SizedBox(width: 12),
                    Expanded(
                      flex: 5,
                      child: Image.asset(
                        type.image,
                        height: 185,
                        fit: BoxFit.contain,
                        excludeFromSemantics: true,
                      ),
                    ),
                  ],
                ),
        ),
      ],
    ),
  );

  Widget _copy() => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      if (confirmed) ...[
        const StatusTag('이 유형으로 확인했어요', waiting: false),
        const SizedBox(height: 8),
      ],
      Text(
        type.label,
        style: const TextStyle(
          fontSize: 24,
          height: 1.25,
          fontWeight: FontWeight.w800,
          color: AppColors.ink,
        ),
      ),
      const SizedBox(height: 4),
      Text(
        type.subtitle,
        style: TextStyle(
          fontSize: 15,
          fontWeight: FontWeight.w700,
          color: type.inkColor,
        ),
      ),
      const SizedBox(height: 6),
      KoText(type.motto, style: const TextStyle(fontSize: 14, height: 1.5)),
      const SizedBox(height: 14),
      Wrap(spacing: 8, runSpacing: 8, children: actions),
    ],
  );
}

class _Heading extends StatelessWidget {
  const _Heading(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Semantics(
    header: true,
    child: KoText(
      text,
      style: const TextStyle(
        fontSize: 15.5,
        height: 1.4,
        fontWeight: FontWeight.w800,
        color: AppColors.ink,
      ),
    ),
  );
}

/// 대화에서 하지 못한 생활 이야기를 한 줄로 덧붙이고 '다시 살펴보기'를 누르는 칸(번호 9).
class _NoteForm extends StatefulWidget {
  const _NoteForm({required this.chat});
  final RecommendChatController chat;

  @override
  State<_NoteForm> createState() => _NoteFormState();
}

class _NoteFormState extends State<_NoteForm> {
  late final _input = TextEditingController(text: widget.chat.lifeNote);
  String? _error;

  void _submit() {
    final text = _input.text.trim();
    if (looksPrivate(text)) {
      return setState(() => _error = '이름, 전화번호, 자세한 주소는 적지 말아 주세요.');
    }
    setState(() => _error = null);
    widget.chat.setLifeNote(text);
  }

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isNarrow = MediaQuery.sizeOf(context).width < 460;
    final field = TextField(
      controller: _input,
      maxLength: 200,
      onSubmitted: (_) => _submit(),
      decoration: InputDecoration(
        hintText: '생활 선호를 덧붙여 보세요 (예: 퇴근 뒤 헬스장에 자주 가고 강아지를 키워요)',
        counterText: '',
        errorText: _error,
      ),
    );
    final button = OutlinedButton(
      onPressed: _submit,
      style: OutlinedButton.styleFrom(minimumSize: const Size(112, 48)),
      child: const Text('다시 살펴보기'),
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (isNarrow) ...[
          field,
          const SizedBox(height: 8),
          button,
        ] else
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(child: field),
              const SizedBox(width: 8),
              button,
            ],
          ),
        const SizedBox(height: 6),
        const KoText(
          '이름·전화번호·상세주소는 적지 마세요. 수입·직업·나이는 유형 근거로 사용하지 않아요.',
          style: smallMuted,
        ),
      ],
    );
  }
}
