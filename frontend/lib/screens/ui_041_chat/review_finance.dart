import 'package:material_ui/material_ui.dart';

import '../../app/theme.dart';
import '../../data/models/finance.dart';
import '../../widgets/formatters.dart';
import '../../widgets/ko_text.dart';
import '../../widgets/card_frame.dart';
import '../../widgets/input_fields.dart';
import 'recommend_chat_controller.dart';

/// 확인 카드의 독립 예산(UI-005·006). 실수령액과 저축할 돈만 꼭 받고, 빈칸과 0을 구분한다.
class ReviewFinance extends StatelessWidget {
  const ReviewFinance({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final finance = chat.answers.finance;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _RentCap(chat: chat),
        const SizedBox(height: 16),
        FieldGrid(
          children: [
            for (final key in FinanceKey.values)
              NumberField.money(
                label: key.label,
                hint: key.hint,
                won: finance[key],
                onChanged: (won) =>
                    chat.setFinance(chat.answers.finance.withValue(key, won)),
                helper: key == FinanceKey.initialExtra
                    ? '이사·중개·가구 비용 합계예요. 100만 원은 예시라 고치거나 지울 수 있어요.'
                    : null,
                emptyError: switch (key) {
                  FinanceKey.income => '꼭 필요해요. 금액을 적어 주세요.',
                  FinanceKey.expenses => '꼭 필요해요. 금액을 적어 주세요.',
                  FinanceKey.savingGoal => '꼭 필요해요. 저축하지 않으면 0을 적어 주세요.',
                  _ => null,
                },
              ),
          ],
        ),
        const SizedBox(height: 16),
        Foldout(
          title: '생활비를 항목별로 적기 (선택)',
          note: _expenseNote(finance),
          children: [
            FieldGrid(
              children: [
                for (final name in expenseItems)
                  NumberField.money(
                    label: name,
                    hint: '쓰지 않으면 0',
                    won: finance.expenseByItem[name],
                    onChanged: (won) => chat.setFinance(
                      chat.answers.finance.withExpenseItem(name, won),
                    ),
                  ),
              ],
            ),
          ],
        ),
        const SizedBox(height: 14),
        if (chat.financeShown)
          FinanceResult(chat: chat)
        else
          OutlinedButton(
            onPressed: chat.showFinance,
            child: const Text('간단히 계산하기'),
          ),
      ],
    );
  }

  /// 빈칸은 0원이 아니라 아직 안 적은 항목이라고 알려 준다.
  String _expenseNote(FinanceInput finance) {
    final missing = [
      for (final name in expenseItems)
        if (!finance.expenseByItem.containsKey(name)) name,
    ];
    if (missing.length == expenseItems.length) {
      return '적은 항목을 더해 한 달 생활비에 넣어 드려요.';
    }
    final total = '합계 ${formatManwon(finance[FinanceKey.expenses])}';
    return missing.isEmpty
        ? total
        : '$total · 아직 안 적은 항목: ${missing.join(', ')}. 쓰지 않으면 0을 적어 주세요.';
  }
}

/// '낼 수 있는 월세'와 '내가 정한 월세'는 다른 값이라 나란히 보여 준다.
class _RentCap extends StatelessWidget {
  const _RentCap({required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final maxRent = chat.plan.maxRentWon;
    final rent = chat.answers.rentWon;
    final over = maxRent == null || rent == null ? 0 : rent - maxRent;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(13),
      decoration: BoxDecoration(
        color: AppColors.notice,
        borderRadius: BorderRadius.circular(11),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          KoText(
            maxRent == null
                ? '실수령액, 생활비, 저축할 돈을 모두 적으면 낼 수 있는 월세를 알려 드려요.'
                : '낼 수 있는 월세 ${formatManwon(maxRent)} · 내가 정한 최대 월세 ${formatManwon(rent)}',
            style: const TextStyle(fontWeight: FontWeight.w700),
          ),
          if (over > 0) KoText('${formatManwon(over)} 많아요', style: warningText),
        ],
      ),
    );
  }
}

/// 예산 계산 결과. 빠진 값은 0원으로 보지 않고 미확인으로 둔다.
class FinanceResult extends StatelessWidget {
  const FinanceResult({super.key, required this.chat});
  final RecommendChatController chat;

  @override
  Widget build(BuildContext context) {
    final summary = chat.financeSummary;
    if (summary == null) {
      return const KoText(
        '수입·모은 돈·생활비 가운데 아는 금액을 적으면 계산해 드려요.',
        style: smallMuted,
      );
    }
    final months = summary.monthsToSave;
    final maxRent = summary.maxRentWon;
    final rent = chat.answers.rentWon;
    final over = maxRent == null || rent == null ? 0 : rent - maxRent;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        ValueRow('한 달 남는 돈 · 저축 전', formatManwon(summary.remainingWon)),
        ValueRow('저축한 뒤 남는 돈', formatManwon(summary.afterSavingWon)),
        ValueRow('독립 준비 금액', formatManwon(summary.preparationWon)),
        ValueRow('비상금까지 남기려면 부족한 돈', formatManwon(summary.shortageWon)),
        ValueRow(
          '부족한 돈을 모으는 기간',
          summary.cannotSave
              ? '저축할 돈이 없어 계산할 수 없어요'
              : months == null
              ? '미확인'
              : '$months개월',
        ),
        ValueRow('낼 수 있는 월세 · 저축한 뒤', formatManwon(maxRent)),
        ValueRow('마련할 수 있는 보증금', formatManwon(summary.maxDepositWon)),
        if (over > 0)
          KoText(
            '희망 월세가 낼 수 있는 월세보다 ${formatManwon(over)} 많아요.',
            style: warningText,
          ),
        if ((summary.remainingWon ?? 0) < 0)
          const KoText('생활비와 월세가 수입보다 많아요. 금액을 다시 살펴보세요.', style: warningText),
        const SizedBox(height: 8),
        KoText(
          '남는 돈 = 수입 − 생활비 − 월세\n'
          '준비 금액 = 보증금 + 초기 부대비 (${formatManwon(chat.answers.finance[FinanceKey.initialExtra])})\n'
          '낼 수 있는 월세 = 수입 − 생활비 − 저축할 돈\n'
          '마련할 수 있는 보증금 = 모은 돈 − 비상금 − 초기 부대비\n'
          '빠진 값은 미확인으로 두었어요. 실제 비용은 달라질 수 있어요.',
          style: smallMuted,
        ),
      ],
    );
  }
}
