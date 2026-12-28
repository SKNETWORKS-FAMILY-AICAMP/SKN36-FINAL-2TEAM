import 'package:material_ui/material_ui.dart';

import '../../app/life_type_look.dart';
import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../data/models/life_type.dart';
import '../../widgets/app_dialog.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import 'life_type_card.dart';
import '../../widgets/private_input.dart';
import 'recommend_chat_controller.dart';

/// 생활유형의 이유를 보고, 다른 유형을 살펴보고 고르는 창.
Future<void> showLifeTypeDialog(
  BuildContext context,
  RecommendChatController chat,
) => showAppDialog<void>(
  context,
  title: '나의 생활유형',
  maxWidth: 760,
  children: [_LifeTypePages(chat: chat)],
);

class _LifeTypePages extends StatefulWidget {
  const _LifeTypePages({required this.chat});
  final RecommendChatController chat;

  @override
  State<_LifeTypePages> createState() => _LifeTypePagesState();
}

class _LifeTypePagesState extends State<_LifeTypePages> {
  bool _showsAll = false;

  /// 정하기 전에 살펴보는 유형.
  LifeType? _preview;

  RecommendChatController get chat => widget.chat;

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: chat,
    builder: (context, _) => Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Align(
          alignment: Alignment.centerLeft,
          child: SegmentedButton<bool>(
            showSelectedIcon: false,
            segments: const [
              ButtonSegment(value: false, label: Text('내 결과와 이유')),
              ButtonSegment(value: true, label: Text('유형 10종')),
            ],
            selected: {_showsAll},
            onSelectionChanged: (pages) => setState(() {
              _showsAll = pages.single;
              _preview = null;
            }),
          ),
        ),
        const SizedBox(height: 16),
        if (_showsAll) _gallery() else ..._result(context),
      ],
    ),
  );

  void _look(LifeType type) => setState(() {
    _preview = type;
    _showsAll = false;
  });

  List<Widget> _result(BuildContext context) {
    final type = _preview ?? chat.shownLifeType;
    final reading = chat.lifeReading;
    if (type == null) {
      return [
        if (reading.isMixed) ...[
          const CardTitle('지금은 한 유형으로 정하지 않았어요'),
          const SizedBox(height: 6),
          const KoText('말씀하신 여러 선호 중 어느 쪽이 더 가까운지 그림을 눌러 살펴보세요.'),
          const SizedBox(height: 14),
          _TypeTiles(
            types: [for (final c in reading.candidates) c.type],
            selected: null,
            onTap: _look,
          ),
        ] else ...[
          const LifeTypeBanner(
            title: '아직 생활 선호를 더 알아보고 있어요',
            subtitle: '',
            message: '비어 있는 정보를 추측하거나, 기본 유형을 붙이지 않아요. 유형 없이 추천을 계속해도 괜찮아요.',
            types: [],
          ),
          TextButton(
            onPressed: () => setState(() => _showsAll = true),
            child: const Text('유형 10종 둘러보기'),
          ),
        ],
        const SizedBox(height: 18),
        _NoteForm(chat: chat),
      ];
    }
    final confirmed = type == chat.answers.lifeType;
    final previewing = _preview != null && !confirmed;
    final evidence = reading.evidenceOf(type);
    return [
      LifeTypeBanner(
        title: type.label,
        subtitle: type.subtitle,
        message: type.motto,
        types: [type],
        status: confirmed ? '이 유형으로 확인했어요' : null,
        confirmed: confirmed,
      ),
      const SizedBox(height: 18),
      _Heading(previewing ? '이 유형을 살펴보고 있어요' : '왜 이렇게 읽었나요?'),
      if (previewing)
        const KoText('마음에 들면 ‘이 유형으로 결정’을 눌러 주세요. 누르기 전에는 지금 유형이 바뀌지 않아요.')
      else if (evidence.isEmpty)
        const KoText('현재 대화에는 이 유형을 제안할 근거가 없어요. 직접 선택한 선호로만 표시해요.')
      else
        LifeEvidenceList(evidence: evidence),
      const SizedBox(height: 8),
      KoText(type.description),
      const SizedBox(height: 18),
      const _Heading('함께 살펴볼 생활시설'),
      KoText(
        [
          for (final name in type.facilities)
            name == facilityWithoutData ? '$name(자료 준비 중)' : name,
        ].join(' · '),
      ),
      if (type == LifeType.leisure)
        const KoText(
          '쇼핑은 자료 준비 중이에요. 없는 자료를 0점으로 계산하지 않아요.',
          style: smallMuted,
        ),
      if (type == LifeType.vehicle)
        const KoText(
          '시설 목록에서는 주유소를 참고할 수 있어요. 실제 주차 가능 여부나 자동차 경로를 제공하는 기능은 아니에요.',
          style: smallMuted,
        ),
      const SizedBox(height: 8),
      KoText(lifeTypeEffect(chat.answers, type), style: smallMuted),
      const SizedBox(height: 16),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          if (!confirmed)
            FilledButton(
              onPressed: () {
                applyLifeType(context, chat, type, byHand: previewing);
                Navigator.pop(context);
              },
              child: Text(previewing ? '이 유형으로 결정' : '이 유형이 맞아요'),
            ),
          OutlinedButton(
            onPressed: () => setState(() => _showsAll = true),
            child: const Text('다른 유형 고르기'),
          ),
          if (confirmed)
            OutlinedButton(
              onPressed: () {
                applyLifeType(context, chat, null);
                Navigator.pop(context);
              },
              child: const Text('유형 반영하지 않기'),
            ),
        ],
      ),
      const SizedBox(height: 18),
      _NoteForm(chat: chat),
    ];
  }

  Widget _gallery() => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      const KoText('눌러서 살펴보세요. ‘이 유형으로 결정’을 누르기 전에는 지금 유형이 바뀌지 않아요.'),
      for (final (title, isHanji) in const [
        ('단지 다섯 · 먹고, 쉬고, 돌보는 일상', false),
        ('한지 다섯 · 배우고, 움직이고, 즐기는 일상', true),
      ]) ...[
        const SizedBox(height: 18),
        _Heading(title),
        const SizedBox(height: 6),
        _TypeTiles(
          types: [
            for (final type in LifeType.values)
              if (type.isHanji == isHanji) type,
          ],
          selected: chat.shownLifeType,
          onTap: _look,
        ),
      ],
      const SizedBox(height: 14),
      const KoText(
        '수입·직업·나이를 유형 근거로 사용하지 않아요. 휴식형도 쉬고 싶은 생활 방식을 직접 말했을 때만 제안해요.',
        style: smallMuted,
      ),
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
        fontSize: 16,
        height: 1.6,
        fontWeight: FontWeight.w800,
        color: AppColors.ink,
      ),
    ),
  );
}

class _TypeTiles extends StatelessWidget {
  const _TypeTiles({
    required this.types,
    required this.selected,
    required this.onTap,
  });
  final List<LifeType> types;
  final LifeType? selected;
  final ValueChanged<LifeType> onTap;

  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, constraints) {
      final columns = constraints.maxWidth < 420 ? 2 : 3;
      final width = (constraints.maxWidth - (columns - 1) * 10) / columns;
      return Wrap(
        spacing: 10,
        runSpacing: 10,
        children: [
          for (final type in types)
            SizedBox(
              width: width,
              child: Semantics(
                button: true,
                selected: type == selected,
                child: Material(
                  color: type.tint,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                    side: BorderSide(
                      color: type == selected
                          ? AppColors.green
                          : Colors.transparent,
                      width: 2,
                    ),
                  ),
                  clipBehavior: Clip.antiAlias,
                  child: InkWell(
                    onTap: () => onTap(type),
                    child: Padding(
                      padding: const EdgeInsets.all(10),
                      child: Column(
                        children: [
                          Image.asset(
                            type.image,
                            height: 92,
                            excludeFromSemantics: true,
                          ),
                          const SizedBox(height: 8),
                          KoText(
                            type.label,
                            textAlign: TextAlign.center,
                            style: const TextStyle(
                              fontSize: 14.5,
                              fontWeight: FontWeight.w800,
                              color: AppColors.ink,
                            ),
                          ),
                          KoText(
                            type.subtitle,
                            textAlign: TextAlign.center,
                            style: TextStyle(
                              fontSize: 12.5,
                              color: type.inkColor,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
        ],
      );
    },
  );
}

/// 대화에서 하지 못한 생활 이야기를 덧붙이는 칸.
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
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const _Heading('생활 선호를 더 알려 주세요'),
      const SizedBox(height: 6),
      TextField(
        controller: _input,
        maxLength: 200,
        minLines: 1,
        maxLines: 3,
        decoration: InputDecoration(
          hintText: '예: 집에서 쉬는 걸 좋아하고 강아지를 키워요',
          errorText: _error,
        ),
      ),
      OutlinedButton(onPressed: _submit, child: const Text('다시 읽어 보기')),
    ],
  );
}
