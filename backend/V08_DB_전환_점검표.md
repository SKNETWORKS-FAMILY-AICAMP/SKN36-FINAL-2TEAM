# #200 V08 DB 전환 점검표

팀 가이드 순서에 따라 FastAPI OpenAPI에 등록된 **91개 메서드·경로**를 점검했다. 현재 **코드 전환 77개, 부분 전환 0개, 미전환 0개, DB 직접 호출 없음 14개**다. 코드 전환은 V08 조회·저장·권한 경로를 연결한 상태다. 공용 자료 이관과 운영 서비스 연동의 검증 여부는 아래에 별도로 기록했다.

## 모듈·워커 의존성

| 영역 | 남은 DB 작업 또는 확인 기준 |
| --- | --- |
| account | 프로필 저장과 탈퇴 접수·카카오 연결 해제·파기 워커를 연결했다. 실제 카카오 호출은 별도 검증이 필요하다. |
| chats | `chat.sessions/messages`와 요청 재전송을 연결했다. 과거 메시지에 없던 인용·응답 상태는 복원하지 못한다. |
| contracts | 문서 접수·승인·추출·등록·기존 계약 교체·파기와 특약 분석 큐를 연결했다. 운영 OCR·VLM, 표준 기준과 과거 자료 이관은 확인이 필요하다. |
| comparisons | 본인의 게시 추천이 참조한 활성·승인 거래 판본의 표본으로 비용을 계산한다. |
| notifications | 조회·읽음·납부는 `life.notifications`, 기기 등록·해제는 `life.push_devices`로 전환했다. 규칙의 라이프사이클과 기기별 발송 기록·워커는 별도 전환이 필요하다. |
| designs | 초안·확정판·채팅 생활유형 분석과 가중치 저장을 연결했다. 스냅샷이 없는 과거 확정판 응답은 복원이 남았다. |
| guest | 시장 비교는 승인된 거래 뷰를 읽는다. 그 외 공개 API의 모델·로컬 자료는 각 제공자 범위를 따른다. |
| policies | `policy.published`를 읽으며 회원 후보 필터는 `reco.published`의 소유권을 확인한다. |
| recommendations | 승인 판본의 신규 접수, 후보 수, 게시 결과, 재시도를 연결했다. 전체 게시 응답 호환과 실제 실행 워커 검증이 남았다. |
| regions | 현재 로컬 파일 또는 카카오 주소 제공자. V08 출처 전환 시 승인된 `ref/core` 뷰와 배포 판본을 검증 |
| reports | 0009의 전용 큐와 별도 워커 로그인으로 확정 설계·게시 추천을 보고서로 저장한다. 공용 배포 전 추가 테이블·권한 검토가 필요하다. |
| visits | 현재 방문 양식은 코드 기본값. 방문·점검 저장 API는 별도 V08 `life` 모델 필요 |
| health | V08 기본 역할과 전환 경로의 DB 접근. 전체 워커 준비 상태는 별도 |
| 워커 | V08 문서 처리·만료, 특약 분석, 계정 파기 및 보고서 큐를 추가했다. 추천 실행과 일정·푸시 발송 워커 전환은 남았다. |
| DB 관리 | 공용 DB에서 설치·적재 또는 권한 변경은 실행하지 않았다. `0018_notifications.py`는 이전 Alembic 경로의 잔여물이며 V08 배포에 실행하는 파일이 아니다. V08 알림 규칙·발송 구현에 필요한 변경이 확인되면 새 번호의 SQL 변경으로 관리한다. |

## API별 현황

| 메서드·경로 | OpenAPI operation ID | 상태 |
| --- | --- | --- |
| `POST /api/v1/auth/kakao/start` | `startKakaoLogin` | 전환 |
| `POST /api/v1/auth/kakao` | `loginWithKakao` | 전환 |
| `POST /api/v1/auth/refresh` | `refreshAccessToken` | 전환 |
| `POST /api/v1/auth/logout` | `logoutUser` | 전환 |
| `GET /api/v1/users/me` | `getCurrentUser` | 전환 |
| `DELETE /api/v1/users/me` | `deleteCurrentUser` | 전환 |
| `PATCH /api/v1/users/me` | `updateCurrentUser` | 전환 |
| `POST /api/v1/users/me/deletion-reauth/start` | `startDeletionReauthentication` | 전환 |
| `POST /api/v1/users/me/deletion-reauth` | `reauthenticateForDeletion` | 전환 |
| `GET /api/v1/users/me/weights/latest` | `getLatestWeights` | 전환 |
| `POST /api/v1/chats` | `createChat` | 전환 |
| `GET /api/v1/chats` | `listChats` | 전환 |
| `POST /api/v1/chats/{chat_id}/messages` | `sendChatMessage` | 전환 |
| `GET /api/v1/chats/{chat_id}/messages` | `listChatMessages` | 전환 |
| `DELETE /api/v1/chats/{chat_id}` | `deleteChat` | 전환 |
| `GET /api/v1/chats/{chat_id}/context` | `getChatContext` | 전환 |
| `PATCH /api/v1/chats/{chat_id}/context` | `updateChatContext` | 전환 |
| `POST /api/v1/comparisons` | `compareRegions` | 전환 |
| `POST /api/v1/contracts/documents` | `uploadContractDocument` | 전환 |
| `GET /api/v1/contracts/documents/{document_id}/status` | `getContractDocumentStatus` | 전환 |
| `DELETE /api/v1/contracts/documents/{document_id}` | `deleteContractDocument` | 전환 |
| `POST /api/v1/contracts/documents/{document_id}/mask` | `requestContractMaskCheck` | 전환 |
| `GET /api/v1/contracts/documents/{document_id}/mask` | `getContractMaskCheck` | 전환 |
| `POST /api/v1/contracts/documents/{document_id}/mask/approve` | `approveContractMask` | 전환 |
| `POST /api/v1/contracts/documents/{document_id}/extract` | `extractContractFields` | 전환 |
| `GET /api/v1/contracts/documents/{document_id}/fields` | `getContractFields` | 전환 |
| `PUT /api/v1/contracts/documents/{document_id}/fields` | `updateContractFields` | 전환 |
| `POST /api/v1/contracts/documents/{document_id}/clause-analysis` | `analyzeContractDocument` | 전환 |
| `GET /api/v1/contracts/documents/{document_id}/clause-analysis` | `getContractDocumentAnalysis` | 전환 |
| `POST /api/v1/contracts` | `saveLeaseContract` | 전환 |
| `GET /api/v1/contracts` | `listLeaseContracts` | 전환 |
| `PATCH /api/v1/contracts/{contract_id}` | `updateLeaseContract` | 전환 |
| `DELETE /api/v1/contracts/{contract_id}` | `deleteLeaseContract` | 전환 |
| `POST /api/v1/contracts/{contract_id}/clause-analysis` | `analyzeLeaseContract` | 전환 |
| `GET /api/v1/contracts/{contract_id}/clause-analysis` | `getLeaseContractAnalysis` | 전환 |
| `GET /api/v1/contracts/{contract_id}/standard-comparison` | `compareLeaseContractWithStandard` | 전환 |
| `GET /api/v1/notification-rules` | `listNotificationRules` | 전환 |
| `POST /api/v1/notification-rules` | `createNotificationRule` | 전환 |
| `PATCH /api/v1/notification-rules/{rule_id}` | `updateNotificationRule` | 전환 |
| `DELETE /api/v1/notification-rules/{rule_id}` | `deleteNotificationRule` | 전환 |
| `POST /api/v1/notification-rules/price-watch` | `createPriceWatchRule` | 전환 |
| `POST /api/v1/notification-rules/policy-deadline` | `createPolicyDeadlineRule` | 전환 |
| `GET /api/v1/notifications` | `listNotifications` | 전환 |
| `PATCH /api/v1/notifications/{notification_id}/read` | `readNotification` | 전환 |
| `POST /api/v1/notifications/read-all` | `readAllNotifications` | 전환 |
| `POST /api/v1/notifications/read-batch` | `readSelectedNotifications` | 전환 |
| `PATCH /api/v1/notifications/{notification_id}/payment` | `confirmRentPayment` | 전환 |
| `POST /api/v1/users/me/devices` | `registerPushDevice` | 전환 |
| `DELETE /api/v1/users/me/devices/{device_id}` | `detachPushDevice` | 전환 |
| `POST /api/v1/designs` | `createDesign` | 전환 |
| `GET /api/v1/designs` | `listDesigns` | 전환 |
| `GET /api/v1/designs/{design_id}` | `getDesign` | 전환 |
| `PATCH /api/v1/designs/{design_id}` | `updateDesign` | 전환 |
| `PUT /api/v1/designs/{design_id}/expenses` | `replaceExpenses` | 전환 |
| `PUT /api/v1/designs/{design_id}/location` | `setDesignLocation` | 전환 |
| `PUT /api/v1/designs/{design_id}/housing-conditions` | `setHousingConditions` | 전환 |
| `POST /api/v1/designs/{design_id}/missing-expenses/check` | `checkMissingExpenses` | 전환 |
| `POST /api/v1/designs/{design_id}/calculate` | `calculateDesign` | 전환 |
| `POST /api/v1/designs/{design_id}/revisions` | `confirmDesignRevision` | 전환 |
| `GET /api/v1/designs/{design_id}/revisions` | `listDesignRevisions` | 전환 |
| `POST /api/v1/designs/{design_id}/lifestyle/questions` | `getLifestyleQuestions` | 전환 |
| `POST /api/v1/designs/{design_id}/lifestyle/analyze` | `analyzeLifestyle` | 전환 |
| `PUT /api/v1/designs/{design_id}/weights` | `updateWeights` | 전환 |
| `POST /api/v1/designs/{design_id}/budget/compare` | `compareMemberBudget` | 전환 |
| `POST /api/v1/guest/designs/calculate` | `calculateGuestDesign` | DB 직접 호출 없음 |
| `POST /api/v1/guest/legal/ask` | `askGuestLegalQuestion` | DB 직접 호출 없음 |
| `POST /api/v1/guest/chats/messages` | `sendGuestChatMessage` | DB 직접 호출 없음 |
| `POST /api/v1/guest/budget/compare` | `compareGuestBudget` | 전환 |
| `POST /api/v1/guest/lifestyle/analyze` | `analyzeGuestLifestyle` | DB 직접 호출 없음 |
| `POST /api/v1/guest/recommendations` | `createGuestRecommendation` | DB 직접 호출 없음 |
| `GET /api/v1/policies` | `listPolicies` | 전환 |
| `POST /api/v1/recommendations/candidates` | `previewCandidates` | 전환 |
| `POST /api/v1/recommendations` | `createRecommendation` | 전환 |
| `GET /api/v1/recommendations/{job_id}` | `getRecommendationJob` | 전환 |
| `GET /api/v1/recommendations/{job_id}/items` | `listRecommendationItems` | 전환 |
| `GET /api/v1/recommendations/{job_id}/items/{item_id}` | `getRecommendationItem` | 전환 |
| `POST /api/v1/recommendations/{job_id}/retry` | `retryRecommendation` | 전환 |
| `GET /api/v1/regions` | `listRegionHierarchy` | DB 직접 호출 없음 |
| `GET /api/v1/regions/{dong_id}/boundary` | `getRegionBoundary` | DB 직접 호출 없음 |
| `GET /api/v1/regions/{dong_id}/facilities` | `listRegionFacilities` | DB 직접 호출 없음 |
| `GET /api/v1/regions/{dong_id}/price-distribution` | `getPriceDistribution` | DB 직접 호출 없음 |
| `GET /api/v1/regions/{dong_id}/legal-dong-prices` | `listLegalDongPrices` | DB 직접 호출 없음 |
| `GET /api/v1/regions/search` | `searchRegions` | DB 직접 호출 없음 |
| `GET /api/v1/locations/search` | `searchLocations` | DB 직접 호출 없음 |
| `POST /api/v1/reports` | `createReport` | 전환 |
| `GET /api/v1/reports` | `listReports` | 전환 |
| `GET /api/v1/reports/{report_id}/status` | `getReportStatus` | 전환 |
| `GET /api/v1/reports/{report_id}` | `getReport` | 전환 |
| `GET /api/v1/visits/templates` | `getVisitTemplate` | DB 직접 호출 없음 |
| `GET /api/v1/health/live` | `getLiveness` | DB 직접 호출 없음 |
| `GET /api/v1/health/ready` | `getReadiness` | 전환 |

## 마지막 4개 전환과 검증

| API | 전환 범위와 실제 연동 확인 사항 |
| --- | --- |
| `getDesign` | V08 계산 스냅샷을 우선 사용한다. 과거 확정판의 승인된 API 원본이 `design.api_revision_archive`에 있으면 중개수수료와 예산 초과 확인 여부까지 기존 응답 필드로 반환한다. 보관 원본이 없는 확정판은 저장된 항목과 기존 안내를 반환한다. 공용 과거 확정판 원본은 확인하거나 적재하지 못했다. |
| `listRecommendationItems` | 본인의 게시 추천을 읽는다. 과거 게시 행에서 주택 유형별 표본 수 또는 면적 제외 수가 비어 있으면 동일 후보 ID의 승인된 `reco.api_item_sample_archive` 값을 읽는다. 실제 과거 추천의 표본 원본이 없는 경우 기존 `503`이 유지된다. |
| `getRecommendationItem` | 동일 추천 작업의 본인 후보와 대표점만 읽는다. 대표점 표본 수가 비어 있으면 동일 후보·대표점 번호의 `reco.api_point_sample_archive` 값을 읽는다. 실제 과거 대표점 집계는 확인하거나 적재하지 못했다. |
| `getReadiness` | V08 저장소의 조회와 `V08_REQUIRED_WORKERS`에 지정된 각 워커의 최근 2분 신호를 확인한다. 추천 DB가 설정된 경우 추천 워커가 검사 대상에 자동으로 포함된다. 지정 워커의 신호가 없거나 만료되면 기존 `503 NOT_READY`를 반환한다. 이 신호는 워커의 DB 순회를 확인하며 외부 평가와 푸시 수신의 성공 여부는 별도 검증 대상이다. |

- 0017은 승인된 원본 이관 대상 3개와 워커별 상태 기록 함수를 추가한다. 회원 API 역할에는 보관 원본의 소유자 범위 조회만 허용한다. 확정판·추천 삭제 시 연결된 보관 행도 삭제된다.
- 운영 원본 이관에는 원래 확정판의 API 스냅샷, 게시 후보별 주택 유형 수·면적 제외 수, 대표점별 표본 수가 필요하다. 격리 테스트에는 이 자료를 합성해 넣었다. 공용 DB의 읽기 전용 카탈로그에서는 `reco.published`가 확인됐다. 확인한 보관 테이블 3개와 `ops.api_worker_heartbeat`는 공용 카탈로그에 없었다. 변경 SQL과 적재는 격리 DB에서만 실행했다.
- 운영 추천 평가·실제 통근·푸시 수신은 검증하지 못했다. 푸시 워커를 필수 검사 대상으로 지정하려면 해당 워커가 전용 `eh_v08_notifier` 로그인으로 `ops.api_worker_pulse('notifier')`를 기록해야 한다. 이번 작업에서는 푸시 워커의 외부 연동을 실행하지 않았다.
- 새 격리 PostgreSQL에 0001~0017을 순서대로 적용해 **통합 테스트 12개 통과**를 확인했다. 보관 원본이 있는 확정판, 게시 추천의 목록·상세, 타인 접근 차단, 워커 역할별 권한과 준비 상태를 검증했다. 점검표의 메서드·경로·operation ID 91개를 실제 OpenAPI와 대조했다.
- 전체 백엔드 회귀는 **883개 통과, 16개 건너뜀**이다. 건너뛴 16개 중 V08 PostgreSQL 통합 12개는 위 격리 실행에서 모두 통과했다.

## 마지막 6개 후속 검증

| API | 이번 변경 및 남은 범위 |
| --- | --- |
| `listChatMessages` | 본인 과거 메시지의 인용 ID를 승인된 출처에 연결했다. 미승인 출처와 원문은 노출하지 않는다. 과거에 저장되지 않은 답변 상태는 기존 nullable 필드로 반환한다. |
| `getDesign` | API 스냅샷이 없는 과거 확정판도 저장된 설계 조건·생활비·계산값을 읽는다. 저장되지 않은 중개수수료와 상세 계산 근거는 복원할 수 없다. |
| `createRecommendation` | 추천 워커가 V08 작업을 선점하고 평가 결과를 검증해 네이티브 게시 함수에 저장한다. 타인 차단과 동일 요청 키, 선점 후 `SUCCEEDED`까지 확인했다. |
| `listRecommendationItems`, `getRecommendationItem` | 검증된 후보로 서울 전체와 선택 지역의 기본 및 조건 내 순위를 게시한다. 목록·상세와 타인 차단을 확인했다. 과거 게시물에서 필수 표본 집계가 누락된 경우 `503`을 유지한다. |
| `getReadiness` | 추천 워커를 설정하면 최근 2분 이내의 정상 순회 기록을 확인한다. 워커 시작 전 또는 기록 만료 시 `503`, 새 기록 후 `200`을 확인했다. 푸시 워커와 외부 제공자의 상태는 확인하지 못했다. |

- 0016은 승인된 인용의 메타데이터 조회, 선택 지역 게시 순위 검증, 추천 워커 순회 기록을 추가한다. 격리 PostgreSQL에서만 적용했다. 공용 DB는 읽기 전용으로 접속을 시도했으나 시간 초과로 이번 상태를 확인하지 못했다.
- 추천 워커는 `DATABASE_RECOMMENDATION_URL`에 `eh_r3_worker` 전용 로그인, `V08_RECOMMENDATION_ENDPOINT`에 HTTPS 평가 어댑터, `MODEL_SERVICE_TOKEN`에 서비스 토큰을 사용한다. 요청은 판본 정보·공간 및 주거 조건·가중치를 담는다. 어댑터 응답은 후보·표본·대표점을 담은 `rows`와 선택 사항 `partial`, `warning_code`, `missing_reason`으로 구성된다. 순위는 백엔드에서 만들고 PostgreSQL에서 검증한다.
- 격리 PostgreSQL 통합 테스트 **11개가 통과**했다. 큐·권한·게시는 실제 PostgreSQL에서 실행했고 평가는 HTTP 테스트 대역으로 수행했다. 현재 작업 환경에는 V08 평가 어댑터 주소와 추천 워커 DB URL 설정이 없었다. 운영 어댑터의 요청·응답 호환, 운영 데이터 판본, 실제 통근 결과와 푸시 수신은 검증하지 못했다.
- 점검표의 메서드·경로·operation ID 91개를 OpenAPI와 다시 대조했다.
- 전체 백엔드 회귀는 **883개 통과, 15개 건너뜀**이다. 건너뛴 15개 중 V08 PostgreSQL 통합 11개는 별도 격리 실행에서 모두 통과했다.

## 12개 후속 전환과 검증

| API | 이번 변경 및 검증 범위 |
| --- | --- |
| `getLifestyleQuestions`, `analyzeLifestyle` | 확정판 질문 ID와 프로필을 V08에 저장한다. 채팅 분석은 본인 추천 대화의 안전한 사용자 발화만 읽고 외부 호출 후 소유권·설계 버전·발화 변경을 재확인한다. |
| `updateWeights`, `getLatestWeights` | 기존 요청의 개별 시설·수동 가중치를 저장하고 동일한 요청은 같은 ID를 반환한다. 네이티브 V08 가중치는 순위에 맞는 45/35/20과 50/30/20을 모두 허용한다. 저장 시각이 없는 과거 네이티브 자료에는 `LEGACY_UNKNOWN`을 유지한다. |
| `saveLeaseContract` | 정리가 끝난 문서로 기존 계약을 교체하면서 계약 ID를 유지하고 버전을 올린다. 기본 문서 등록 검증과 정규 특약 복사를 재사용하며 대상 계약·문서의 소유권을 확인한다. 파일과 임시 문서는 V08 등록 규칙에 따라 소비된다. |
| `createRecommendation`, `getRecommendationJob` | 검증된 네이티브 가중치와 활성 승인 판본의 `recommendation_runtime`이 있을 때 V08 큐에 접수한다. 모델·산식·대표점·통근 버전을 고정한다. 승인 가중치가 없는 조합은 접수 전에 거절하며, 동일 키의 재전송은 기존 작업을 반환하고 그 키를 다른 요청에 쓰면 `409`를 반환한다. 타인 접근 차단과 `QUEUED` 응답을 검증했다. |
| `listRecommendationItems`, `getRecommendationItem` | 게시 뷰의 본인 항목과 실제 표본만 사용한다. 현 게시 함수의 `SELECTED` 목록 미지원과 과거 게시 자료의 주택 유형별 건수·면적 제외 수·대표점 표본 수가 남았다. |
| `getDesign`, `listChatMessages` | 새 V08 기록은 기존 응답 모델로 읽는다. 과거 설계의 계산 스냅샷, 과거 메시지의 누락된 인용·응답 상태는 원본 또는 이관 자료가 필요하다. |
| `getReadiness` | 회원 역할의 문서·분석·보고서·가중치·추천 후보·재시도 저장소와 인증 역할을 검사한다. 추천·푸시 워커의 생존 및 실제 외부 제공자 연결 확인은 남았다. |

- 0012~0015는 질문·프로필·가중치 이력, 추천 접수 식별, 가중치 비율, 계약 교체 함수를 추가한다. 공용 DB에서는 명시적인 읽기 전용 트랜잭션을 확인하고 게시 추천 뷰의 존재를 카탈로그로 조회했다. 개발자 역할로 뷰 데이터 자체를 읽는 것은 권한으로 차단됐다. SQL 적용과 데이터 작성은 격리 DB에서만 했다.
- 새 격리 PostgreSQL에 0001~0015를 적용해 **통합 테스트 11개 통과**를 확인했다. 추천 접수·중복 방지, 45/35/20 접수와 50/30/20 네이티브 저장, 계약 문서 교체, 생활유형과 가중치 소유권을 시험했다. 기존 계약과 교체 문서의 특약 분석 번호가 모두 1이면 기존 이력을 유지하고 새 계약 버전의 특약은 번호 2로 저장한다. 실제 운영 판본의 추천 생성과 워커 실행은 검증하지 못했다.
- 점검표의 메서드·경로·operation ID 91개를 실제 OpenAPI와 대조했다.
- 전체 백엔드 회귀는 **883개 통과, 15개 건너뜀**이다. 건너뛴 15개 중 V08 PostgreSQL 통합 11개는 위 격리 실행에서 모두 통과했다.

## 직전 검증과 범위

- 이전 단계에서 41개 전환에 24개를 추가해 전환 65개, 부분 10개, 미전환 2개에 도달했다.
- 계정은 연령대·가구원 수 업데이트, 카카오 Mock 재인증·연결 해제, 별도 파기 역할의 `DELETED` 전환을 검증했다. 문서는 업로드 → 검사·마스킹 → 승인 → 필드 추출·수정·확인 → 원본 정리 → 계약 등록을 시험했다. 문서·등록 계약의 특약 분석 상태, 재전송, 이전 버전 거부 및 타인의 접근 차단을 확인했다. 실제 카카오, OCR, VLM, 특약 모델은 연결하지 않았다.
- 이 단계에서 계약 등록의 기존 계약 교체 경로는 검증하지 않았다. API 특약 분석은 `contract.api_analysis_jobs`에 보관하며 네이티브 `contract.contract_clauses`와의 상호 조회는 별도 작업이다. 파일 워커에서 검증한 범위는 현재 V08 앱이 저장한 격리 파일이다.
- 승인된 합성 거래 35건과 통근 Mock으로 회원·비회원 시장 비교를 검증했다. 추천 지역 비용 비교는 같은 판본의 표본을 읽어 기존 비용 산식을 사용한다. 활성 판본 없음과 거래 승인 누락도 확인했다. 운영 거래·통근 결과는 확인하지 못했다.
- 후보 수, 게시 추천 목록·상세, 본인 후보로 정책 조회, 추천 포함 보고서, 보고서 상태·목록·상세를 확인했다. 재시도는 기본 V08 함수로 접수하고 동일한 키의 재호출과 타인의 접근을 시험했다. 재시도 이후 실제 추천 실행은 검증하지 못했다. V08의 완료 상태 `PARTIAL`은 기존 응답 enum의 `SUCCEEDED`에 매핑하고, 목록·상세에는 게시 결과의 경고를 반영한다.
- 추천 목록·상세는 기존 응답의 주택 유형별 건수와 면적 제외 건수, 대표점 표본 수를 받는 경우 반환한다. 게시 자료에 필수 표본 정보가 없으면 `503`을 반환한다. 현재 기본 게시 함수는 `SELECTED` 순위 저장을 지원하지 않아 이 요청의 전체 응답 호환이 남았다.
- 초안 생활유형·조건 질문과 분석은 연결했다. 확정판 질문·응답 저장과 채팅 신호 기반 생활유형 분석은 이전 DB 경로가 남아 있다. **미전환**은 `updateWeights`, `createRecommendation` 두 개다. V08의 45/35/20 제약, 목표 50/30/20, 7그룹과 14개 시설의 판본·매핑 및 `ready` 규칙을 일치시켜야 한다.
- 0006~0011은 문서 상태·특약 분석·프로필·보고서·추천 후보 조회·재시도 키를 보완한다. 공용 DB에 설치·데이터 적재·권한 변경은 실행하지 않았다. 이번 공용 접속은 읽기 전용 조회를 두 차례 시도했으나 시간 초과로 현재 상태를 재확인하지 못했다.
- 새 격리 PostgreSQL 16에 기준 스키마·정책과 0001~0011을 적용해 통합 테스트 10개 통과를 재현했다. FastAPI가 만든 OpenAPI의 메서드·경로·operation ID 91개가 이 표와 일치했다.
- V08 PostgreSQL 통합을 포함한 최종 전체 백엔드 회귀 결과는 **893개 통과, 4개 건너뜀**이다.

### 격리 테스트 재현

`V08_TEST_ADMIN_URL`에는 같은 격리 DB의 관리자 접속 URL을 지정한다. 테스트가 대상 워커의 heartbeat를 초기화하고 CSV 기반 합성 생활유형 프리셋을 준비하는 데 사용한다.

- 회원이 생활유형 모델 프로필 없이 명시적으로 저장한 수동 가중치는 추천 접수 시 동일한 ID로 실행용 가중치에 연결된다. 승인된 `balanced` 프리셋의 7그룹 비중, 실행 모드와 카탈로그를 확인한다. 모델 프로필이 있는 요청은 기존 확정 가중치 검증 경로를 사용한다.
- 메시지는 저장·재전송·목록 조회 모두 UTC로 반환한다. 격리 DB의 `Asia/Seoul` 세션에서도 응답의 타임스탬프가 같은지 검증한다.
- 격리 PostgreSQL에서 0001~0020 적용과 V08 통합 테스트 14개 통과를 확인했다. 새 회원 추천·KST 채팅·heartbeat 테스트 3개는 같은 DB에서 연속 두 번 통과했다. PostgreSQL 연결 설정을 별도로 주지 않은 전체 백엔드 회귀 테스트는 889개 통과, 22개 건너뜀이다.
- 공용 PostgreSQL 16.16은 읽기 전용으로 조회했다. `design.api_preference_weights`, `ops.api_worker_heartbeat`, `reco.preview_dongs`는 카탈로그 조회에서 확인되지 않았고 `ref.lifestyle_presets`는 비어 있었다. 공용 DB에 마이그레이션이나 데이터를 적용하지 않았다.

1. 격리 DB에 기준 스키마·정책과 0001~0020, `backend/tests/integration/v08_reference_fixture.sql`을 적용한다. 인증·회원 API·문서·파기·보고서 역할 로그인 URL을 각각 `V08_TEST_IDENTITY_URL`, `V08_TEST_API_URL`, `V08_TEST_DOCUMENT_URL`, `V08_TEST_ERASER_URL`, `V08_TEST_REPORT_URL`에 설정한다. 격리 테스트는 같은 `eh_r3_worker` 로그인으로 추천 워커도 실행한다.
2. 활성 판본 없이 `test_v08_report_workflow`를 실행해 합성 확정 설계·보고서를 만든다. 이후 같은 격리 DB에 `backend/tests/integration/v08_recommendation_fixture.sql`을 실행한다.
3. 추천 픽스처가 출력한 회원·추천·확정판·실패 작업 값을 `V08_TEST_PUBLISHED_RECOMMENDATION_SUBJECT`, `V08_TEST_PUBLISHED_RECOMMENDATION_JOB`, `V08_TEST_PUBLISHED_RECOMMENDATION_REVISION`, `V08_TEST_FAILED_RECOMMENDATION_JOB`에 넣는다. `V08_TEST_ACTIVE_RECOMMENDATION_RELEASE`와 `V08_TEST_APPROVED_MARKET_RELEASE`는 `1`로 설정한다.

```powershell
python -m pytest backend/tests/integration/test_v08_cutover.py -q --tb=short
python -m pytest backend/tests -q --tb=short
```

## 부분 전환 참고 사항

- 로그아웃은 요청한 본인 기기를 먼저 해제한 뒤 갱신 세션 계열을 철회한다. API 역할과 인증 역할이 별도 트랜잭션을 쓰므로 기기 해제가 실패하면 세션을 철회하지 않고 재시도할 수 있다.
- 설계 상세는 초안과 0001 적용 후 API가 저장한 확정판을 지원한다. 과거 스냅샷이 없는 확정판은 기존 응답을 복원할 수 없다. 설계 프로필의 미지원 값과 법정동 선택은 저장 전에 알린다.
- 최신 가중치 조회는 생성 시각이 없는 V08 이력을 `LEGACY_UNKNOWN`으로 반환한다.
- 채팅은 V08의 안전한 본문을 읽으며, 0004 적용 후 API가 기록한 답변 상태와 인용 메타데이터를 복원한다. 그 이전에 메타데이터 없이 저장된 메시지에는 없는 정보를 추가하지 않는다.
- 준비 상태는 인증 역할과 회원 API 역할의 기본 접근만 확인한다. V08의 문서·추천·발송 워커 준비 상태 검증은 별도다.

## 팀 문서와 함께 확인할 항목

- 시장 비교 SQL은 `release_id/record_id/monthly_rent_won` 기준 거래를 사용한다. V08의 `trade_id/rent_won` 기준 승인 뷰와 읽기 권한을 함께 확정한다. 활성·승인·공개되지 않은 자료는 API에 노출하지 않는다.
- 추천 저장은 V08의 `reco.runs → ops.jobs → reco.candidates → reco.published`를 따른다. 가중치는 별도 R2-T03 호출을 유지할 수 없으므로 R2-T02의 `ready`, `validation_errors`, `group_weights`, `group_catalog`, 버전 조합을 모델 팀과 맞춘다. `ready=false`는 실행을 막는다. 기존 45/35/20 DB 제약과 제안된 50/30/20의 교체 시점, 14개 시설과 7그룹 매핑도 확정한다.
- #184의 파일 정리에는 `contract.request_file_delete`, 문서 역할의 `contract.confirm_file_deleted` 및 권한 경계가 있다. #188의 특약 분석은 `contract.contract_clauses`와 별도의 작업 상태를 구분해야 한다. 보고서와 문서 분석 작업을 추천 큐에 넣기 전에 지원되는 작업 유형을 확인한다.
- V08 마이그레이션 SQL이나 권한 변경을 공용 DB에 적용하지 않았다. 공용 개발자 계정을 애플리케이션 역할로 사용하지 않는다.

## 이전 검증 기록

- OpenAPI 91개 중 V08 분기 연결 37개, 부분 전환 6개, DB 직접 호출 없음 14개, 전환 대상 34개다. 분기 연결 수는 PostgreSQL에서 각 요청 형태를 모두 검증했다는 뜻이 아니다.
- 0001은 계산 응답과 확정 시 확인 여부, 0002는 계약 유형과 특약 API 필드, 0003은 알림 규칙의 기준 시각을 보완한다. 공용 DB에는 실행하지 않았다. 날짜 변경, 계약 삭제, 알림 작성의 정상 동작은 격리 환경에서 확인한다.
- 공용 `escapehome_dev_v08`은 `dev_backend`의 읽기 전용 트랜잭션으로 조회했다. PostgreSQL 16.16, PostGIS·pgvector, `contract.file_cleanup_queue`와 공개 정책·추천 뷰가 확인되었다. `life.notification_deliveries`, `ops.reports`, `ops.report_jobs`는 없었다.
- 계약서 검사·추출·파일 수명, 특약 분석 작업, 채팅 생성 응답, 추천 작업·가중치·보고서, 알림 발송 워커와 탈퇴 정리는 계속 전환 대상이다. 지표와 백그라운드 작업까지 확인하는 준비 상태 전환도 남아 있다.
- 후속 전체 백엔드 회귀는 883개 통과, 5개 건너뜀이다. 격리 V08 PostgreSQL 테스트 1개를 별도 실행해 통과했으며 공용 DB에서는 행을 저장하거나 변경하지 않았다.

## 직전 작업 기록

- 91개 중 V08 분기 연결 41개, 부분 전환 12개, 남은 전환 대상 24개, DB 직접 호출 없음 14개다.
- 채팅은 메시지 쌍과 검증한 도우미 메타데이터를 `chat.messages`에 저장한다. 동일 메시지 ID와 동일 본문은 저장된 응답을 재사용하며, 같은 ID에 다른 본문은 `409`다. 외부 모델 호출로 트랜잭션을 다시 열 때 인증된 회원의 RLS 바인딩을 복원한다.
- 탈퇴 재인증 시작·확인과 `auth.my_purge()` 접수까지 검증했다. 외부 카카오 연결 해제, 원본 파일 제거, 최종 파기 워커는 연결되지 않았다. 공용 환경에서 탈퇴 생명주기를 검증한 결과는 없다.
- 계약 문서 상태는 공개 필드만 읽는다. 검사·필드 조회는 V08의 기초 상태와 추출 항목을 읽지만 파일 처리, 수정 버전, 특약 추출과 분석 일치 검증이 남아 있다.
- 회원·비회원 시장 비교는 V08의 `core.active_trades` 경로를 사용한다. 0005는 이 승인 뷰의 조회 권한만 추가한다. 격리 테스트에서 뷰 접근과 활성 판본 없음 처리를 확인했다. 운영 활성 판본과 실제 표본·통근 데이터까지 연결한 결과는 없다.
- 추천 작업 상태는 V08의 `ops.jobs`를 읽는다. V08의 `PARTIAL`은 기존 상태 enum의 `SUCCEEDED`로 표시하지만 추천 결과 목록과 상세는 이번에 전환되지 않았다. 최신 가중치 조회는 생성 시간이 확인되지 않은 V08 이력을 `LEGACY_UNKNOWN`으로 반환한다.
- 공용 DB에 변경 SQL을 실행하지 않았다. 이전 작업에서 읽기 전용으로 조회한 기록은 유지했으며, 재개 후 읽기 전용 재조회는 접속 시간이 초과됐다. 0001~0005는 격리 DB에만 적용했다.
- 재개 후 전체 백엔드 회귀 테스트는 883개 통과, 9개 건너뜀이다. 별도로 실행한 격리 V08 PostgreSQL 테스트 5개는 모두 통과했다.

## 기존 ORM 메타데이터와 격리 PostgreSQL 컬럼 대조

기존 ORM 28개 테이블을 `001_schema.sql`과 `003_policy.sql`을 적용한 격리 PostgreSQL의 정보 스키마와 비교했다. **없음**은 같은 스키마·이름의 표가 없다는 뜻이다. 대체 후보와 동작 차이는 위 모듈 표 및 `database/docs/Backend.md`에 기록되어 있다. 컬럼 이름의 일치는 타입·제약·권한의 일치를 보증하지 않는다.

| ORM 테이블 | V08 동명 표 | 기존 ORM에만 있는 컬럼 | V08에만 있는 컬럼 |
| --- | --- | --- | --- |
| `account.account_deletions` | 없음 | 해당 없음 | 해당 없음 |
| `account.auth_sessions` | 없음 | 해당 없음 | 해당 없음 |
| `account.deletion_authorizations` | 없음 | 해당 없음 | 해당 없음 |
| `account.kakao_accounts` | 없음 | 해당 없음 | 해당 없음 |
| `account.kakao_flows` | 없음 | 해당 없음 | 해당 없음 |
| `account.kakao_signups` | 없음 | 해당 없음 | 해당 없음 |
| `account.push_devices` | 없음 | 해당 없음 | 해당 없음 |
| `account.user_consents` | 없음 | 해당 없음 | 해당 없음 |
| `account.user_profiles` | 없음 | 해당 없음 | 해당 없음 |
| `account.users` | 없음 | 해당 없음 | 해당 없음 |
| `contract.chat_sessions` | 없음 | 해당 없음 | 해당 없음 |
| `contract.chat_turns` | 없음 | 해당 없음 | 해당 없음 |
| `contract.clause_analysis_jobs` | 없음 | 해당 없음 | 해당 없음 |
| `contract.contract_documents` | 동명 | `owner_id`, `status`, `verification_status`, `document_version`, `check_version`, `verification_version`, `consent_version`, `received_at`, `file_delete_at`, `delete_target`, `delete_retry_at`, `work_until`, `work_id`, `findings`, `approval_token`, `fields`, `evidence`, `field_version`, `confirmed` | `user_id`, `version`, `object_key`, `file_digest`, `created_at`, `expires_at`, `mask_state`, `approved_version`, `approved_at`, `confirmed_at`, `processing_id`, `processing_state`, `error_code`, `deposit_won`, `rent_won`, `management_won`, `start_date`, `end_date`, `payment_day`, `address_cipher`, `lease_type`, `field_evidence` |
| `contract.contract_reminders` | 없음 | 해당 없음 | 해당 없음 |
| `contract.lease_contracts` | 없음 | 해당 없음 | 해당 없음 |
| `contract.notification_deliveries` | 없음 | 해당 없음 | 해당 없음 |
| `contract.notification_rules` | 없음 | 해당 없음 | 해당 없음 |
| `contract.notifications` | 없음 | 해당 없음 | 해당 없음 |
| `design.design_calculations` | 없음 | 해당 없음 | 해당 없음 |
| `design.design_revisions` | 동명 | `draft_version`, `input`, `calculation`, `data_version`, `formula_version`, `created_at` | `monthly_expenses_total_won`, `age_band`, `destination_name`, `preferred_dongs`, `min_deposit_won`, `max_deposit_won`, `rent_limit_won`, `housing_types`, `area_min_m2`, `area_max_m2`, `longitude`, `latitude`, `commute_limit_min`, `confirmed_at`, `selected_gu_codes`, `selected_dong_codes` |
| `design.designs` | 동명 | `assets`, `monthly_income`, `profile`, `active_revision_id`, `expenses`, `location`, `housing`, `version`, `status`, `calculation_stale` | `draft_version`, `monthly_income_won`, `assets_won`, `expense_total_won`, `expense_codes`, `expense_amounts`, `destination_name`, `destination_lon`, `destination_lat`, `max_commute_minutes`, `gu_codes`, `dong_codes`, `housing_codes`, `rent_limit_won`, `max_deposit_won`, `min_deposit_won`, `area_min_m2`, `area_max_m2`, `age_band`, `guest_imported_at` |
| `design.lifestyle_profiles` | 없음 | 해당 없음 | 해당 없음 |
| `design.lifestyle_question_sets` | 없음 | 해당 없음 | 해당 없음 |
| `design.preference_weights` | 동명 | `weights`, `lifestyle_profile_id`, `created_at` | `input_id`, `housing_cost_weight`, `commute_weight`, `facility_weight`, `lifestyle_type`, `preset_version`, `classifier_version`, `facility_weights`, `rule_version`, `catalog_version` |
| `ops.jobs` | 동명 | `user_id`, `revision_id`, `weight_id`, `idempotency_key`, `snapshot`, `result`, `finished_at` | `run_id`, `job_type`, `resource_id`, `warning_code`, `missing_reason`, `attempt`, `stage`, `progress`, `worker_id`, `lease_expires_at`, `available_at`, `completed_at` |
| `ops.report_jobs` | 없음 | 해당 없음 | 해당 없음 |
| `ops.reports` | 없음 | 해당 없음 | 해당 없음 |
