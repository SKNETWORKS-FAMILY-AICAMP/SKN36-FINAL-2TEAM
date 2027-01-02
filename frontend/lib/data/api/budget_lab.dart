import '../repositories.dart';
import 'api_client.dart';

/// 이 주소는 별도 개발 서버에만 있다. 모델 서버를 화면에서 직접 호출하지 않는다.
class ApiBudgetLab implements BudgetLabRepository {
  const ApiBudgetLab(this.client);
  final ApiClient client;

  @override
  Future<BudgetTurn> send(
    String text,
    Map<String, int> values, {
    bool confirm = false,
  }) async {
    final data = await client.post('/lab/budget-turn', {
      'text': text,
      'values': values,
      'action': confirm ? 'confirm' : 'answer',
    });
    try {
      final budget = data['budget'] as Map<String, dynamic>?;
      final result = budget == null
          ? null
          : (
              rent: budget['calculated_rent_limit_won'] as int,
              raw: budget['raw_monthly_surplus_won'] as int,
              deposit: budget['calculated_deposit_limit_won'] as int?,
            );
      return BudgetTurn(
        data['message'] as String,
        Map<String, int>.from(data['values'] as Map),
        List<String>.from(data['summary'] as List),
        data['can_confirm'] as bool,
        result,
      );
    } on TypeError {
      throw const DataException(unreadableResponseMessage);
    }
  }
}
