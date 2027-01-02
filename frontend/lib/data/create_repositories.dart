import 'api/api_client.dart';
import 'api/budget_lab.dart';
import 'api/member_workflow.dart';
import 'api/api_guest_recommendation_repository.dart';
import 'fake/fake_repositories.dart';
import 'repositories.dart';

/// 서버 주소가 있으면 추천만 실제 저장소로 바꾸고, 없으면 전부 가짜로 둔다.
AppRepositories createRepositories() {
  const baseUrl = String.fromEnvironment('API_BASE_URL');
  final fake = createFakeRepositories();
  const lab = bool.fromEnvironment('BUDGET_LAB');
  const memberLab = bool.fromEnvironment('MEMBER_LAB');
  const memberApi = bool.fromEnvironment('MEMBER_WORKFLOW');
  if (baseUrl.isEmpty && !lab && !memberLab && !memberApi) return fake;
  if ((lab && (memberApi || memberLab)) || (memberLab && memberApi)) {
    throw StateError('대화 실행 모드를 한 가지만 선택해 주세요.');
  }
  return AppRepositories(
    memberWorkflow: (memberLab || memberApi)
        ? MemberWorkflowApi(
            lab: memberLab,
            baseUrl: memberLab ? 'http://127.0.0.1:8766' : baseUrl,
          )
        : null,
    budgetLab: lab
        ? ApiBudgetLab(ApiClient(baseUrl: 'http://127.0.0.1:8765'))
        : null,
    auth: fake.auth,
    chat: fake.chat,
    contract: fake.contract,
    legal: fake.legal,
    map: fake.map,
    notices: fake.notices,
    places: fake.places,
    plan: fake.plan,
    policies: fake.policies,
    profile: fake.profile,
    recommendation: baseUrl.isEmpty
        ? fake.recommendation
        : ApiGuestRecommendationRepository(
            client: ApiClient(baseUrl: baseUrl),
            places: fake.places,
            memberRecommendations: fake.recommendation,
            isMember: () => fake.auth.member != null,
          ),
    records: fake.records,
    visits: fake.visits,
  );
}
