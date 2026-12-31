-- Synthetic reference data for the isolated V08 integration test database only.
INSERT INTO ref.admin_dongs(dong, name, gu, gu_code)
VALUES ('1111051500', '테스트 행정동', '종로구', '11110')
ON CONFLICT (dong) DO NOTHING;

INSERT INTO ref.housing_types(code) VALUES ('APARTMENT')
ON CONFLICT (code) DO NOTHING;

INSERT INTO policy.youth_policies(policy_key,version,title,summary,source_uri,category,region_scope,opens_on,closes_on,
                                  period_status,display_placement,published_at)
VALUES
 ('V08_TEST_PUBLISHED','1','합성 공개 정책','통합 테스트용 정책','https://example.test/policy',
  'SUPPORT','NATION',DATE '2020-01-01',DATE '2099-12-31','VALID','CARD',now() - interval '1 hour'),
 ('V08_TEST_PRIVATE','1','합성 미공개 정책','통합 테스트용 정책','https://example.test/policy',
  'SUPPORT','NATION',DATE '2020-01-01',DATE '2099-12-31','VALID','CARD',NULL)
ON CONFLICT (policy_key,version) DO NOTHING;
