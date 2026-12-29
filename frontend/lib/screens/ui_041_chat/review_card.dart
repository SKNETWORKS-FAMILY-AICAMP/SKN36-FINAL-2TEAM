import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/conditions.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import 'condition_fields.dart';
import '../../widgets/input_fields.dart';
import 'recommend_chat_controller.dart';
import 'review_finance.dart';
import 'review_weights.dart';

/// 확인 카드. 조건·예산·비중을 한 장에서 확인하고, 추천은 맨 아래 버튼을 눌러야
/// 한 번만 요청한다.
class ReviewCard extends StatefulWidget {
  const ReviewCard({super.key, required this.chat, required this.submitKey});
  final RecommendChatController chat;

  /// 맨 아래 버튼의 자리. 화면 밖에 있으면 입력창 위에 같은 버튼을 보여 준다.
  final GlobalKey submitKey;

  @override
  State<ReviewCard> createState() => ReviewCardState();
}

class ReviewCardState extends State<ReviewCard> {
  final _form = GlobalKey<FormState>();
  final _conditionsKey = GlobalKey();
  final _financeKey = GlobalKey();
  final _lifeKey = GlobalKey();
  final _moreFields = ExpansibleController();
  final _lifeTune = ExpansibleController();
  String? _problem;

  @override
  void dispose() {
    _moreFields.dispose();
    _lifeTune.dispose();
    super.dispose();
  }

  void submit() {
    final problem = widget.chat.reviewProblem;
    final fieldsAreValid = _form.currentState!.validate();
    if (fieldsAreValid && problem == null) {
      setState(() => _problem = null);
      widget.chat.submitReview();
      return;
    }
    setState(() => _problem = problem?.message ?? '표시된 칸을 고치거나 비워 주세요.');
    if (problem == ReviewProblem.lifeAllOff) _lifeTune.expand();
    if (const [
      ReviewProblem.depositRange,
      ReviewProblem.sizeRange,
      ReviewProblem.sizeWithHouse,
    ].contains(problem)) {
      _moreFields.expand();
    }
    final part = switch (problem) {
      ReviewProblem.lifeAllOff => _lifeKey,
      ReviewProblem.income || ReviewProblem.savingGoal => _financeKey,
      _ => _conditionsKey,
    };
    Scrollable.ensureVisible(
      part.currentContext!,
      duration: MediaQuery.disableAnimationsOf(context)
          ? Duration.zero
          : const Duration(milliseconds: 250),
    );
  }

  @override
  Widget build(BuildContext context) {
    final chat = widget.chat;
    final editing = chat.isEditing;
    return Form(
      key: _form,
      child: CardFrame(
        label: editing ? '바꾼 뒤 다시 추천받아요' : '추천 전에 함께 확인해요',
        title: editing ? '조건과 비중을 바꿔 볼까요?' : '이렇게 이해했어요',
        children: [
          ReviewPart(
            key: _conditionsKey,
            number: 1,
            title: '내 조건 고치기',
            description: '대화에서 들은 값이에요. 다르면 고쳐 주세요. 출근하는 곳과 통근시간은 꼭 필요해요.\n시세는 새로 계약한 거래 기준이에요. 갱신 계약은 금액이 다를 수 있으니 직접 확인해 주세요.',
            children: [
              FieldGrid(
                children: [
                  for (final key in ConditionKey.values)
                    conditionInput(
                      key,
                      value: chat.answers.field(key).value,
                      onChanged: (value) => chat.setCondition(key, value),
                      fromAi:
                          chat.answers.field(key).hasValue &&
                          !chat.answers.field(key).confirmed,
                    ),
                ],
              ),
              const SizedBox(height: 16),
              _MoreFields(chat: chat, controller: _moreFields),
            ],
          ),
          ReviewPart(
            key: _financeKey,
            number: 2,
            title: '내 독립 예산',
            description: '월 실수령액과 매달 저축할 돈은 꼭 필요해요. 저축하지 않으면 0을 적어 주세요. 나머지는 비워 두어도 돼요.\n생활비는 독립한 뒤에 들 관리비·공과금·식비·교통비를 어림잡아 더하고, 월세와 저축은 빼 주세요.',
            children: [ReviewFinance(chat: chat)],
          ),
          ReviewPart(
            key: _lifeKey,
            number: 3,
            title: '비중 조절',
            description:
                '가장 중요한 것을 고르면 비중이 자동으로 바뀌어요. 추천은 맨 아래 버튼을 누를 때 한 번만 계산해요.',
            children: [ReviewWeights(chat: chat, lifeTune: _lifeTune)],
          ),
          if (_problem case final problem?)
            Padding(
              padding: const EdgeInsets.only(bottom: 10),
              child: Semantics(
                liveRegion: true,
                child: KoText(
                  problem,
                  style: warningText.copyWith(color: AppColors.error),
                ),
              ),
            ),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              FilledButton(
                key: widget.submitKey,
                onPressed: submit,
                child: Text(editing ? '다시 추천받기' : '이 조건으로 동네 찾기'),
              ),
              if (editing)
                OutlinedButton(
                  onPressed: chat.cancelEditing,
                  child: const Text('바꾸지 않고 결과 보기'),
                ),
            ],
          ),
          const SizedBox(height: 10),
          const KoText(
            '버튼을 누르면 위 내용을 모두 확인한 것으로 해요. 비워 둔 조건은 추천에 쓰지 않아요.',
            style: smallMuted,
          ),
        ],
      ),
    );
  }
}

/// 확인 카드의 한 묶음: 번호, 제목, 설명.
class ReviewPart extends StatelessWidget {
  const ReviewPart({
    super.key,
    required this.number,
    required this.title,
    required this.description,
    required this.children,
  });

  final int number;
  final String title;
  final String description;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 22),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const Divider(),
        const SizedBox(height: 18),
        Row(
          children: [
            ExcludeSemantics(
              child: CircleAvatar(
                radius: 13,
                backgroundColor: AppColors.green,
                child: Text(
                  '$number',
                  style: const TextStyle(fontSize: 14, color: Colors.white),
                ),
              ),
            ),
            const SizedBox(width: 9),
            Flexible(
              child: Semantics(
                header: true,
                child: KoText(
                  title,
                  style: const TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.w800,
                    color: AppColors.ink,
                  ),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 7),
        KoText(description, style: smallMuted),
        const SizedBox(height: 16),
        ...children,
      ],
    ),
  );
}

/// 최소 보증금과 전용면적(결정 16번). 비우면 보증금은 0원부터, 면적은 전체를 본다.
class _MoreFields extends StatelessWidget {
  const _MoreFields({required this.chat, required this.controller});
  final RecommendChatController chat;
  final ExpansibleController controller;

  @override
  Widget build(BuildContext context) {
    final answers = chat.answers;
    final size = answers.size ?? SizeRange.any;
    final deposit = answers.depositWon;
    return Foldout(
      controller: controller,
      title: '최소 보증금·전용면적 (선택)',
      note: '비워 두면 전체를 봐요.',
      initiallyOpen: answers.depositMinWon != null || !size.isAny,
      children: [
        FieldGrid(
          children: [
            NumberField.money(
              label: '최소 보증금',
              won: answers.depositMinWon,
              onChanged: chat.setDepositMin,
              hint: '비우면 0',
              helper:
                  '${deposit == null ? '' : '말씀하신 ${formatManwon(deposit)}은 위의 ‘최대 보증금’에 있어요. '}여기는 시세를 볼 때만 쓰고, 순위는 바뀌지 않아요.',
            ),
            _size(
              '전용면적 최소',
              '예: 15',
              size.min,
              (value) => SizeRange(min: value, max: size.max),
            ),
            _size(
              '전용면적 최대',
              '예: 30',
              size.max,
              (value) => SizeRange(min: size.min, max: value),
            ),
          ],
        ),
        const SizedBox(height: 10),
        const KoText(
          '전용면적을 적으면 단독·다가구 거래는 빼요. 면적 기준이 달라서예요.',
          style: smallMuted,
        ),
      ],
    );
  }

  Widget _size(
    String label,
    String hint,
    double? value,
    SizeRange Function(double? value) next,
  ) => NumberField(
    label: label,
    unit: '㎡',
    hint: hint,
    text: value == null
        ? ''
        : value.toString().replaceFirst(RegExp(r'\.0$'), ''),
    parse: double.tryParse,
    onChanged: (num? value) => chat.setSize(next(value?.toDouble())),
  );
}
