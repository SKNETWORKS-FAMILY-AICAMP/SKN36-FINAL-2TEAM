# v08 영역별 관계도

화살표는 자식에서 부모를 가리킨다. 번호는 B3 설계 번호다. 복합키와 복수 참조는 아래 전체 목록을 본다. [컬럼 사전](Tables.md)

## 계정

~~~mermaid
flowchart TD
 T01["01 auth.users"]
 T19["19 auth.actor_bindings"]
 T20["20 auth.refresh_sessions"]
 T21["21 auth.social_accounts"]
 T22["22 auth.user_consents"]
 T23["23 auth.policy_profiles"]
 T24["24 auth.auth_challenges"]
 T19 --> T01
 T24 --> T01
 T23 --> T22
 T23 --> T01
 T20 --> T20
 T20 --> T01
 T21 --> T01
 T22 --> T01
~~~

## 설계

~~~mermaid
flowchart TD
 T01["01 auth.users"]
 T03["03 ops.data_releases"]
 T05["05 ref.housing_types"]
 T06["06 ref.facility_catalog"]
 T07["07 design.designs"]
 T08["08 design.design_results"]
 T09["09 design.expense_items"]
 T10["10 design.design_revisions"]
 T11["11 ref.lifestyle_presets"]
 T12["12 design.preference_inputs"]
 T13["13 design.preference_weights"]
 T08 --> T07
 T08 --> T03
 T10 --> T08
 T07 --> T01
 T09 --> T08
 T12 --> T07
 T13 --> T10
 T13 --> T12
 T13 --> T11
~~~

## 추천과 큐

~~~mermaid
flowchart TD
 T03["03 ops.data_releases"]
 T04["04 ops.release_dongs"]
 T07["07 design.designs"]
 T10["10 design.design_revisions"]
 T13["13 design.preference_weights"]
 T14["14 reco.runs"]
 T15["15 ops.jobs"]
 T16["16 reco.candidates"]
 T17["17 reco.items"]
 T18["18 reco.points"]
 T15 --> T15
 T15 --> T14
 T16 --> T15
 T16 --> T04
 T16 --> T14
 T17 --> T16
 T18 --> T16
 T14 --> T10
 T14 --> T07
 T14 --> T13
 T14 --> T03
~~~

## 대화와 계약

~~~mermaid
flowchart TD
 T01["01 auth.users"]
 T02["02 ref.admin_dongs"]
 T07["07 design.designs"]
 T16["16 reco.candidates"]
 T25["25 chat.sessions"]
 T26["26 chat.messages"]
 T39["39 contract.contract_documents"]
 T40["40 contract.ocr_pages"]
 T41["41 contract.masking_reviews"]
 T42["42 contract.contracts"]
 T43["43 contract.contract_clauses"]
 T26 --> T01
 T26 --> T25
 T25 --> T42
 T25 --> T01
 T25 --> T07
 T43 --> T01
 T43 --> T39
 T43 --> T42
 T39 --> T01
 T42 --> T02
 T42 --> T01
 T42 --> T39
 T42 --> T16
 T41 --> T01
 T41 --> T40
 T40 --> T01
 T40 --> T39
~~~

## 지역 배포

~~~mermaid
flowchart TD
 T02["02 ref.admin_dongs"]
 T03["03 ops.data_releases"]
 T04["04 ops.release_dongs"]
 T27["27 ref.boundaries"]
 T28["28 ref.dong_links"]
 T29["29 ref.legal_dongs"]
 T30["30 ref.parcels"]
 T31["31 core.building_parcels"]
 T32["32 core.buildings"]
 T31 --> T32
 T31 --> T30
 T04 --> T03
 T04 --> T02
 T27 --> T03
 T27 --> T04
 T28 --> T03
 T28 --> T04
 T28 --> T29
 T30 --> T29
~~~

## 분석 데이터

~~~mermaid
flowchart TD
 T03["03 ops.data_releases"]
 T04["04 ops.release_dongs"]
 T05["05 ref.housing_types"]
 T06["06 ref.facility_catalog"]
 T28["28 ref.dong_links"]
 T29["29 ref.legal_dongs"]
 T30["30 ref.parcels"]
 T33["33 core.facilities"]
 T34["34 core.rent_assignments"]
 T35["35 core.rent_transactions"]
 T36["36 core.transit_stops"]
 T37["37 core.interest_rates"]
 T38["38 ops.data_runs"]
 T33 --> T03
 T33 --> T04
 T33 --> T06
 T34 --> T35
 T34 --> T29
 T34 --> T03
 T34 --> T28
 T34 --> T30
 T35 --> T05
 T35 --> T29
 T36 --> T03
 T36 --> T04
 T38 --> T03
 T38 --> T38
~~~

## 정책과 근거

~~~mermaid
flowchart TD
 T01["01 auth.users"]
 T44["44 rag.sources"]
 T45["45 rag.legal_chunks"]
 T46["46 policy.youth_policies"]
 T47["47 policy.policy_eligibility"]
 T48["48 life.policy_bookmarks"]
 T46 -->|parent_id| T46
 T48 --> T01
 T48 --> T46
 T47 --> T46
 T45 --> T44
~~~

## 생활

~~~mermaid
flowchart TD
 T01["01 auth.users"]
 T02["02 ref.admin_dongs"]
 T16["16 reco.candidates"]
 T42["42 contract.contracts"]
 T46["46 policy.youth_policies"]
 T49["49 life.visits"]
 T50["50 life.visit_checks"]
 T51["51 life.notification_rules"]
 T52["52 life.notifications"]
 T53["53 life.push_devices"]
 T51 --> T01
 T51 --> T42
 T51 --> T46
 T51 --> T02
 T52 --> T01
 T52 --> T51
 T53 --> T01
 T50 --> T01
 T50 --> T49
 T49 --> T02
 T49 --> T01
 T49 --> T16
~~~


## 외래 키 86개

|자식|열|부모와 참조 열|
|---|---|---|
|auth.actor_bindings|(user_id)|auth.users(user_id)|
|auth.auth_challenges|(user_id)|auth.users(user_id)|
|auth.policy_profiles|(user_id)|auth.users(user_id)|
|auth.policy_profiles|(user_id, consent_id)|auth.user_consents(user_id, consent_id)|
|auth.refresh_sessions|(user_id)|auth.users(user_id)|
|auth.refresh_sessions|(user_id, rotated_from)|auth.refresh_sessions(user_id, session_id)|
|auth.social_accounts|(user_id)|auth.users(user_id)|
|auth.user_consents|(user_id)|auth.users(user_id)|
|chat.messages|(user_id)|auth.users(user_id)|
|chat.messages|(user_id, session_id)|chat.sessions(user_id, session_id) ON DELETE CASCADE|
|chat.sessions|(user_id)|auth.users(user_id)|
|chat.sessions|(user_id, contract_id)|contract.contracts(user_id, contract_id) ON DELETE SET NULL (contract_id)|
|chat.sessions|(user_id, design_id)|design.designs(user_id, design_id)|
|contract.contract_clauses|(user_id)|auth.users(user_id)|
|contract.contract_clauses|(user_id, contract_id)|contract.contracts(user_id, contract_id) ON DELETE CASCADE|
|contract.contract_clauses|(user_id, document_id)|contract.contract_documents(user_id, document_id) ON DELETE CASCADE|
|contract.contract_documents|(user_id)|auth.users(user_id)|
|contract.contracts|(dong)|ref.admin_dongs(dong)|
|contract.contracts|(item_id)|reco.candidates(item_id)|
|contract.contracts|(user_id)|auth.users(user_id)|
|contract.contracts|(user_id, document_id)|contract.contract_documents(user_id, document_id) ON DELETE SET NULL (document_id)|
|contract.masking_reviews|(user_id)|auth.users(user_id)|
|contract.masking_reviews|(user_id, document_id, page_no)|contract.ocr_pages(user_id, document_id, page_no) ON DELETE CASCADE|
|contract.ocr_pages|(user_id)|auth.users(user_id)|
|contract.ocr_pages|(user_id, document_id)|contract.contract_documents(user_id, document_id) ON DELETE CASCADE|
|core.building_parcels|(building_id)|core.buildings(building_id)|
|core.building_parcels|(parcel_id)|ref.parcels(parcel_id)|
|core.facilities|(catalog_version, code)|ref.facility_catalog(catalog_version, code) MATCH FULL|
|core.facilities|(release_id)|ops.data_releases(release_id)|
|core.facilities|(release_id, dong)|ops.release_dongs(release_id, dong)|
|core.rent_assignments|(legal_code)|ref.legal_dongs(legal_code)|
|core.rent_assignments|(parcel_id, legal_code)|ref.parcels(parcel_id, legal_code)|
|core.rent_assignments|(release_id)|ops.data_releases(release_id)|
|core.rent_assignments|(release_id, dong, legal_code)|ref.dong_links(release_id, dong, legal_code)|
|core.rent_assignments|(trade_id)|core.rent_transactions(trade_id)|
|core.rent_transactions|(housing_code)|ref.housing_types(code)|
|core.rent_transactions|(legal_code)|ref.legal_dongs(legal_code)|
|core.transit_stops|(release_id)|ops.data_releases(release_id)|
|core.transit_stops|(release_id, dong)|ops.release_dongs(release_id, dong)|
|design.design_results|(design_id)|design.designs(design_id)|
|design.design_results|(market_release_id)|ops.data_releases(release_id)|
|design.design_revisions|(design_id, calculation_id)|design.design_results(design_id, calculation_id)|
|design.designs|(user_id)|auth.users(user_id)|
|design.expense_items|(calculation_id, expense_mode)|design.design_results(calculation_id, expense_mode)|
|design.preference_inputs|(design_id)|design.designs(design_id)|
|design.preference_weights|(input_id)|design.preference_inputs(input_id)|
|design.preference_weights|(preset_version, lifestyle_type)|ref.lifestyle_presets(preset_version, lifestyle_type)|
|design.preference_weights|(revision_id)|design.design_revisions(revision_id)|
|life.notification_rules|(dong)|ref.admin_dongs(dong)|
|life.notification_rules|(policy_id)|policy.youth_policies(policy_id)|
|life.notification_rules|(user_id)|auth.users(user_id)|
|life.notification_rules|(user_id, contract_id)|contract.contracts(user_id, contract_id) ON DELETE CASCADE|
|life.notifications|(user_id)|auth.users(user_id)|
|life.notifications|(user_id, rule_id)|life.notification_rules(user_id, rule_id) ON DELETE SET NULL (rule_id)|
|life.policy_bookmarks|(policy_id)|policy.youth_policies(policy_id)|
|life.policy_bookmarks|(user_id)|auth.users(user_id)|
|life.push_devices|(user_id)|auth.users(user_id)|
|life.visit_checks|(user_id)|auth.users(user_id)|
|life.visit_checks|(user_id, visit_id)|life.visits(user_id, visit_id) ON DELETE CASCADE|
|life.visits|(admin_dong_id)|ref.admin_dongs(dong)|
|life.visits|(item_id)|reco.candidates(item_id)|
|life.visits|(user_id)|auth.users(user_id)|
|ops.data_runs|(release_id)|ops.data_releases(release_id)|
|ops.data_runs|(retry_of)|ops.data_runs(data_run_id)|
|ops.jobs|(run_id)|reco.runs(run_id)|
|ops.jobs|(run_id, retry_of)|ops.jobs(run_id, job_id)|
|ops.release_dongs|(dong)|ref.admin_dongs(dong)|
|ops.release_dongs|(release_id)|ops.data_releases(release_id)|
|policy.policy_eligibility|(policy_id)|policy.youth_policies(policy_id)|
|policy.youth_policies|(parent_id)|policy.youth_policies(policy_id)|
|rag.legal_chunks|(source_id)|rag.sources(source_id)|
|reco.candidates|(release_id, dong)|ops.release_dongs(release_id, dong)|
|reco.candidates|(run_id, job_id)|ops.jobs(run_id, job_id)|
|reco.candidates|(run_id, release_id)|reco.runs(run_id, release_id)|
|reco.items|(job_id, item_id)|reco.candidates(job_id, item_id)|
|reco.points|(item_id)|reco.candidates(item_id)|
|reco.runs|(design_id, revision_id)|design.design_revisions(design_id, revision_id)|
|reco.runs|(release_id)|ops.data_releases(release_id)|
|reco.runs|(revision_id, weight_id)|design.preference_weights(revision_id, weight_id)|
|reco.runs|(user_id, design_id)|design.designs(user_id, design_id)|
|ref.boundaries|(release_id)|ops.data_releases(release_id)|
|ref.boundaries|(release_id, dong)|ops.release_dongs(release_id, dong)|
|ref.dong_links|(legal_code)|ref.legal_dongs(legal_code)|
|ref.dong_links|(release_id)|ops.data_releases(release_id)|
|ref.dong_links|(release_id, dong)|ops.release_dongs(release_id, dong)|
|ref.parcels|(legal_code)|ref.legal_dongs(legal_code)|
