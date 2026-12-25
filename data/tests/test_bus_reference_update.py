from copy import deepcopy
import pytest
from data.pipelines import run_bus_reference_update as bus
from data.pipelines import plan_update_batch as planner


def observation_case(changed=False):
    config={'version':1,'tasks':{'t_'+n:['raw:'+n] for n in bus.files.SOURCES}}
    base={'version':1,'scope':'RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT','graph_sha256':planner.digest(config),'sources':{}}
    def snapshot(source,day,sha):
        domain=bus.files.SOURCES[source][0]; prefix=f'raw/{domain}/{source}'
        key=f'{prefix}/runs/202612{day}T000000Z_'+ 'a'*32+'/manifest.json'
        fp=planner.fingerprint([{'key':f'{prefix}/objects/{sha}/f.csv','sha256':sha,'bytes':12}])
        return fp,key
    for source in bus.files.SOURCES:
        fp,key=snapshot(source,'23','a'*64)
        base['sources'][source]={'status':'OBSERVED','snapshots':{fp:[key]}}
    cur=deepcopy(base)
    if changed:
        fp,key=snapshot('bus_stops','24','b'*64); cur['sources']['bus_stops']['snapshots'][fp]=[key]
    report=bus.files.plan(config,base,cur)
    if changed:
        report['status']='FILE_PREPROCESSING_PENDING_HANDLING_REVIEW'
        report['completed']={'bus_stops':{'source':{'source':'bus_stops','fingerprint':fp,'raw_manifest_key':key},'outputs':{'bus_stops':{'rows':2,'quality':'PASS'}}}}
    return config,base,cur,report


def test_unchanged():
    assert bus.select(*observation_case()) is None


def test_changed_requires_completed_output():
    cfg,base,cur,report=observation_case(True)
    assert bus.select(cfg,base,cur,report)[0]['status']=='CHANGED_REVIEW_REQUIRED'
    report['completed']={}
    with pytest.raises(ValueError,match='BUS_FILE_PREPROCESSING_REQUIRED'):bus.select(cfg,base,cur,report)


@pytest.mark.parametrize('field,value',[('current_sha256','invalid'),('service_eligible',True),('checkpoint_advanced',True)])
def test_report_scope(field,value):
    cfg,base,cur,report=observation_case(True);report[field]=value
    with pytest.raises(ValueError,match='BUS_FILE_REPORT_'):bus.select(cfg,base,cur,report)


def test_live_binding_pin():
    cfg,base,cur,report=observation_case(True);report['completed']['bus_stops']['source']['fingerprint']='invalid'
    with pytest.raises(ValueError,match='BUS_SOURCE_BINDING_MISMATCH'):bus.select(cfg,base,cur,report)


VERSION='sha256:'+'a'*64

def test_input_rows():
    row={'record_id':'1','stop_id':'S1','source_version':VERSION,'source_dataset_id':'bus_stops','quality_status':'PASS'}
    bus.validate_input_rows([row],'bus_stops',('stop_id',),VERSION)
    with pytest.raises(ValueError,match='BUS_INPUT_LINEAGE_OR_KEY_INVALID'):
        bus.validate_input_rows([row,dict(row,record_id='2')],'bus_stops',('stop_id',),VERSION)
    with pytest.raises(ValueError,match='BUS_SOURCE_VERSION_INVALID'):
        bus.validate_input_rows([row],'bus_stops',('stop_id',),'bad')


def test_route_sequence():
    row={'record_id':'1','route_id':'R1','stop_id':'N1','stop_sequence':0,'source_version':VERSION,'source_dataset_id':'bus_routes','quality_status':'PASS'}
    with pytest.raises(ValueError,match='BUS_ROUTE_SEQUENCE_INVALID'):
        bus.validate_input_rows([row],'bus_routes',('route_id','stop_sequence'),VERSION)


def fixture():
    stops=[{'record_id':'s1','stop_id':'S1'}]; routes=[{'record_id':'r1','route_id':'R1','stop_id':'N1'}]
    def outputs(emit):
        emit('bus_stop_master','s',{'stop_id':'S1'},[('bus_stops','s1')])
        emit('bus_route_master','r',{'route_id':'R1'},[('bus_routes','r1')])
        emit('bus_route_node_master','n',{'node_id':'N1'},[('bus_routes','r1')])
        emit('bus_route_stop','rs',{'route_key':'r','route_node_key':'n','stop_sequence':1},[('bus_routes','r1'),('bus_route_master','r'),('bus_route_node_master','n')])
        emit('bus_stop_crosswalk_candidate','c',{'route_node_key':'n','stop_key':'s','mapping_status':'CORROBORATED_CANDIDATE','candidate_count':1},[('bus_route_node_master','n'),('bus_stop_master','s')])
    return stops,routes,outputs


def test_build_reconciles():
    s,r,outputs=fixture();tables,edges=bus.build(s,r,lambda _,__,emit:outputs(emit))
    assert set(tables)==set(bus.NAMES) and len(edges)==8


@pytest.mark.parametrize('field,value,reason',[('stop_key','bad','BUS_OUTPUT_FK_INVALID'),('mapping_status','APPROVED','BUS_CROSSWALK_POLICY_INVALID'),('candidate_count',2,'BUS_CROSSWALK_COUNT_MISMATCH')])
def test_invalid_crosswalk(field,value,reason):
    s,r,outputs=fixture()
    def builder(_,__,emit):
        def corrupt(n,k,row,refs):
            if n=='bus_stop_crosswalk_candidate':row=dict(row,**{field:value})
            emit(n,k,row,refs)
        outputs(corrupt)
    with pytest.raises(ValueError,match=reason):bus.build(s,r,builder)


def test_unknown_lineage():
    s,r,outputs=fixture()
    def builder(_,__,emit):
        def corrupt(n,k,row,refs):emit(n,k,row,[('bus_stops','absent')] if n=='bus_stop_master' else refs)
        outputs(corrupt)
    with pytest.raises(ValueError,match='BUS_LINEAGE_INVALID'):bus.build(s,r,builder)


def test_native_crosswalk_if_dependencies_available():
    pytest.importorskip('pyarrow')
    from data.handling.transport.handle_bus_network import build_bus
    from datetime import date
    stop=dict(record_id='s1',stop_id='SEO123456789',stop_name='정류장',mobile_stop_code='12345',lat=37.5,lon=127.0,coordinate_status='VALID',source_version=VERSION,reference_date=date(2026,12,1))
    route=dict(record_id='r1',route_id='R1',stop_id='123456789',route_name='1',stop_sequence=1,stop_name='정류장',ars_id='12345',lat=37.5,lon=127.0,coordinate_status='VALID',source_version=VERSION,reference_period='2026-12')
    tables,edges=bus.build([stop],[route],build_bus)
    assert tables['bus_stop_crosswalk_candidate'][0]['mapping_status']=='CORROBORATED_CANDIDATE'
    assert len(edges)==8
