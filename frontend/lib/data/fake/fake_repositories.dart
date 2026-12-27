import '../repositories.dart';
import 'fake_assistant_data.dart';
import 'fake_auth_repository.dart';
import 'fake_chat_repository.dart';
import 'fake_legal_repository.dart';
import 'fake_map_repository.dart';
import 'fake_member_repositories.dart';
import 'fake_notice_repository.dart';
import 'fake_place_repository.dart';
import 'fake_plan_repository.dart';
import 'fake_policy_repository.dart';
import 'fake_recommendation_repository.dart';
import 'fake_record_repository.dart';

/// 서버 없이 화면을 볼 때 쓰는 한 벌. 회원 여부에 따라 답이 달라지는 저장소는
/// 같은 로그인 상태를 함께 본다.
AppRepositories createFakeRepositories() {
  final auth = FakeAuthRepository();
  final assistant = FakeAssistantData();
  return AppRepositories(
    auth: auth,
    chat: const FakeChatRepository(),
    contract: FakeContractRepository(assistant),
    legal: FakeLegalRepository(assistant),
    map: FakeMapRepository(),
    notices: FakeNoticeRepository(auth),
    places: const FakePlaceRepository(),
    plan: FakePlanRepository(),
    policies: FakePolicyRepository(assistant),
    profile: FakeProfileRepository(),
    recommendation: FakeRecommendationRepository(
      isMember: () => auth.member != null,
    ),
    records: FakeRecordRepository(auth),
    visits: FakeVisitRepository(auth),
  );
}
