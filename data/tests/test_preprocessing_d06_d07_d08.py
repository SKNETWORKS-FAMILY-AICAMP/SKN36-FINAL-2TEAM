import sys, unittest, tempfile, csv, json
from pathlib import Path
from data.common.preprocessing_d06_d07_d08 import *
from data.validation.validate_d06_d07_d08 import validate,validate_run

class Rules(unittest.TestCase):
    def test_zero_and_invalid(self):
        self.assertEqual(int_value('0'),(0,'VALID'))
        self.assertEqual(int_value('-2'),(None,'INVALID_VALUE'))
        self.assertEqual(int_value('1.2'),(None,'INVALID_VALUE'))
        self.assertEqual(int_value(None),(None,'NOT_PROVIDED'))
    def test_dates(self):
        self.assertEqual(date_value('20261218','reference_date'),('2026-12-18','VALID'))
        self.assertIsNone(date_value('20260230','reference_date')[0])
    def test_code_and_coordinate(self):
        s=SPECS['stores'];raw={k:None for k in s['columns']}
        raw.update({'상가업소번호':'00001','상호명':'테스트 상점','시도명':'서울특별시','행정동코드':'11620625','위도':'500','경도':'127'})
        d,_,_,_=normalize(raw,s)
        self.assertEqual(d['facility_id'],'00001')
        self.assertEqual(d['admin_dong_code_raw'],'11620625')
        self.assertIsNone(d['admin_dong_id'])
        self.assertIsNone(d['lat'])
    def test_crs_not_guessed(self):
        s=SPECS['police'];r={k:None for k in s['columns']};r.update(SN='001',FCLT_CD='0005',STDG_CTPV_CD='11',XMAP_CRTS='14137491',YMAP_CRTS='4524187')
        d,_,_,_=normalize(r,s)
        self.assertEqual(d['coordinate_status'],'UNVERIFIED')
        self.assertIsNone(d['lat'])
    def test_scope_unknown_retained(self):
        s=SPECS['culture_library'];r={'seq':'0001','culName':'테스트','culGrpName':'도서관','culTel':None,'culHomeUrl':None,'gpsX':'127','gpsY':'37'}
        d,_,_,_=normalize(r,s)
        self.assertEqual(d['region_status'],'UNVERIFIED')
    def test_duplicate_conflict_reconciliation_and_repeat(self):
        with tempfile.TemporaryDirectory() as p:
            p=Path(p);folder=p/'raw'/'D06_transport'/'bus_fare';folder.mkdir(parents=True)
            cols=list(SPECS['bus_fare']['columns'])
            base=dict(region='서울',bus_type='테스트',age_group='성인',card_fare='100',cash_fare='110',early_fare='0',effective_date='2023-08-12',source_url='https://example.invalid/?api_key=secret')
            rows=[base,dict(base),dict(base,age_group='청소년'),dict(base,age_group='청소년',cash_fare='999'),dict(base,age_group='어린이',card_fare='-1')]
            with (folder/'seoul_bus_fare.csv').open('w',encoding='utf-8-sig',newline='') as f:
                w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(rows)
            src=Source(p/'raw')
            a=process(src,'bus_fare',p/'out',rejected_out=p/'rejected',run_id='test');b=process(src,'bus_fare',p/'out2',rejected_out=p/'rejected2',run_id='test2')
            self.assertEqual((a['accepted'],a['duplicate'],a['rejected'],a['reconciliation_difference']),(1,1,3,0))
            self.assertEqual(a['logical_output_sha256'],b['logical_output_sha256'])
            self.assertEqual(validate(p/'out')['bus_fare']['structural_result'],'PASS')
            log=p/'rejected'/'bus_fare'/'rejected_records.jsonl'
            self.assertTrue(log.exists())
            self.assertEqual(len(log.read_text(encoding="utf-8").splitlines()),3)
            self.assertNotIn('"record":',log.read_text(encoding="utf-8"))
            self.assertFalse((p/'out'/'bus_fare'/'rejected_records.jsonl').exists())
            manifest=json.loads((p/'out'/'bus_fare'/'manifest.json').read_text(encoding="utf-8"))
            self.assertEqual(manifest['source_collection_type'],'LEGACY_SNAPSHOT')
            self.assertFalse(manifest['pointer_published'])
            self.assertTrue(manifest['files'])
            self.assertFalse((p/'out'/'latest_success.json').exists())
            src.close()

if __name__=='__main__':unittest.main()
