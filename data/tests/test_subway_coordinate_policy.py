import unittest
import pandas as pd
from data.integration.transit_quality.apply_subway_coordinate_policy import (
    CODES, correction_plan, patch_spatial, aggregate_counts, meters,
)


def fixture():
    codes=sorted(CODES)
    coords=[37.1+i*0.008 for i in range(34)]
    original=[coords[-1]]+coords[:-1]
    s=pd.DataFrame({"station_code":codes,"handled_record_id":codes,"station_name":["역"+c for c in codes],
                    "operator":"서울교통공사","line_name":"6호선","lat":original,"lon":127.0})
    ref=pd.DataFrame({"외구간_역_수":codes,"역한글명칭":s.station_name,"호선명칭":"6호선",
                      "환승역Y좌표":coords,"환승역X좌표":127.0})
    raw=pd.DataFrame({"역 번호":codes,"역명(한글)":s.station_name,"철도운영기관명":"서울교통공사",
                      "운영노선":"6호선","역 위치(위도)":original,"역 위치(경도)":127.0})
    return s,ref,raw


class TestSubwayCoordinatePolicy(unittest.TestCase):
    def test_confirmed_displacement(self):
        p=correction_plan(*fixture())
        self.assertEqual(len(p),34)
        self.assertTrue(p.shifted_reference_distance_m.eq(0).all())
        self.assertEqual(p.iloc[-1].shifted_source_code,"2615")

    def test_bad_reference_name(self):
        s,r,raw=fixture()
        r.loc[0,"역한글명칭"]="WRONG"
        with self.assertRaisesRegex(ValueError,"name mismatch"):
            correction_plan(s,r,raw)

    def test_wrong_raw_coordinate(self):
        s,r,raw=fixture()
        raw.loc[0,"역 위치(위도)"]=37.5
        with self.assertRaisesRegex(ValueError,"Raw/master"):
            correction_plan(s,r,raw)

    def test_reference_coverage(self):
        s,r,raw=fixture()
        with self.assertRaisesRegex(ValueError,"coverage"):
            correction_plan(s,r.iloc[1:],raw)

    def test_spatial_preserves_raw(self):
        s,r,raw=fixture()
        p=correction_plan(s,r,raw).iloc[:1]
        row=p.iloc[0]
        a=pd.DataFrame([dict(handled_record_id=row.station_key,assignment_status="ASSIGNED",
          resolution_status="NOT_REQUIRED",included_in_observed_count=True,lat=row.original_lat,lon=row.original_lon,
          effective_lat=row.original_lat,effective_lon=row.original_lon,admin_dong_id="old",
          spatial_status="UNIQUE_INTERIOR",assignment_method="PRIMARY_STRICT_INTERIOR",
          resolution_evidence=None,candidate_admin_dong_ids=["old"])])
        out,details=patch_spatial(a,p,lambda lon,lat:"new")
        self.assertEqual(out.iloc[0].lat,a.iloc[0].lat)
        self.assertEqual(out.iloc[0].effective_lat,row.effective_lat)
        self.assertEqual(out.iloc[0].admin_dong_id,"new")
        self.assertEqual(details.iloc[0].old_admin_dong_id,"old")

    def test_aggregate_delta(self):
        a=pd.DataFrame([dict(admin_dong_id="a",dataset="subway_station_master",source_group="SOURCE_SEOUL",
                             assignment_status="ASSIGNED",included_in_observed_count=True)])
        b=a.assign(admin_dong_id="b")
        counts=pd.DataFrame([dict(admin_dong_id=k,dataset="subway_station_master",source_group="SOURCE_SEOUL",
                                   assigned_record_count=n,observed_count=n) for k,n in [("a",1),("b",0)]])
        out,delta=aggregate_counts(counts,a,b)
        self.assertEqual(out.observed_count.tolist(),[0,1])
        self.assertEqual(delta.observed_delta.sum(),0)

    def test_distance(self):
        self.assertAlmostEqual(meters(37,127,37,127),0)
        self.assertGreater(meters(37,127,37.01,127),1000)
