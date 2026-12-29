import 'api/api_client.dart';
import 'api/api_guest_recommendation_repository.dart';
import 'fake/fake_repositories.dart';
import 'repositories.dart';

/// 서버 주소가 있으면 추천만 실제 저장소로 바꾸고, 없으면 전부 가짜로 둔다.
AppRepositories createRepositories() {
  const baseUrl = String.fromEnvironment('API_BASE_URL');
  final fake = createFakeRepositories();
  if (baseUrl.isEmpty) return fake;
  return AppRepositories(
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
    recommendation: ApiGuestRecommendationRepository(
      client: ApiClient(baseUrl: baseUrl),
      places: fake.places,
      memberRecommendations: fake.recommendation,
      isMember: () => fake.auth.member != null,
    ),
    records: fake.records,
    visits: fake.visits,
  );
}
