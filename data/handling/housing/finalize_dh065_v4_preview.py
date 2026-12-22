"""Create a review-only DH-065 evidence package; never publish or change approvals."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

RUN = 'dh065_classification_v4_20261222_122902'
REPEAT = 'dh065_v4_repeat_20261222_123210'
DATASET = 'building_composition_age'
METRIC = 'building_composition_age.parquet'
AUDIT = 'building_population_audit.parquet'
TYPES = ('ALL', 'APARTMENT', 'MULTI_FAMILY', 'OFFICETEL', 'DETACHED', 'OTHER')
BLOCKERS = ('Official use-code mapping and age/type policy approval pending',
            'DH-064/DH-039 spatial assignment not integrated',
            'DH-010 coordinate storage permission pending',
            'Full ancestral raw-source lineage and independent service approval pending')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def safe(root, relative):
    path = (root / relative).resolve()
    require(path.is_relative_to(root), f'Path outside data root: {relative}')
    return path


def entry(root, path):
    return dict(path=path.relative_to(root).as_posix(), sha256=digest(path), bytes=path.stat().st_size)


def verify(root, item):
    path = safe(root, item['path'])
    require(path.is_file() and path.stat().st_size == item['bytes'] and digest(path) == item['sha256'],
            f'File evidence mismatch: {item["path"]}')
    return path


def index_rows(rows, key):
    result = {}
    for row in rows:
        k = row[key]
        require(isinstance(k, str) and bool(k) and k not in result, f'Invalid/duplicate {key}')
        result[k] = row
    return result


def metric_sources(code, kind, audit_id, metric_ids):
    yield metric_ids[code, 'ALL'], audit_id, 'REGION_POPULATION'
    if kind in TYPES[1:]:
        yield metric_ids[code, kind], audit_id, 'TYPE_POPULATION'


def main():
    import pyarrow as pa
    import pyarrow.parquet as pq
    from openpyxl import Workbook
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, default=Path('data'))
    args = parser.parse_args()
    root = args.data_root.resolve()
    preview = root / 'validation' / DATASET / 'preview'
    first = preview / 'runs' / RUN
    repeat = preview / 'runs' / REPEAT
    evidence_path = preview / 'verification' / RUN / 'output_validation.json'
    destination = preview / 'verification' / RUN / 'review_package'
    require(not destination.exists(), f'Already exists: {destination}; no overwrite')
    reports = [read_json(p / 'preview_report.json') for p in (first, repeat)]
    report, second = reports
    evidence = read_json(evidence_path)
    require(evidence['run_id'] == RUN and evidence['repeat_id'] == REPEAT and evidence['status'] == 'PASS', 'Independent verification missing')
    require(evidence['policy_status'] == 'DRAFT' and evidence['service_eligible'] is False, 'Unexpected verification approval')
    for r, run_id in zip(reports, (RUN, REPEAT)):
        require(r['run_id'] == run_id and r['dataset_id'] == DATASET and r['status'] == 'PREVIEW_COMPLETE'
                and r['policy_status'] == 'DRAFT' and r['service_eligible'] is False
                and r['input_integrity'] == r['aggregation_reconciliation'] == 'PASS', 'Invalid preview evidence')
    require(report['inputs'] == second['inputs'] and report['counts'] == second['counts'], 'Repeat inputs/counts mismatch')
    for e in report['inputs']:
        verify(root, e)
    output_entries = {}
    for name in (METRIC, AUDIT):
        es = [next(e for e in r['outputs'] if Path(e['path']).name == name) for r in reports]
        for e, folder in zip(es, (first, repeat)):
            require(verify(root, e) == folder / name, 'Output path mismatch')
        require(es[0]['sha256'] == es[1]['sha256'] == evidence['output_sha256'][name], 'Repeat/output evidence mismatch')
        output_entries[name] = es[0]
    counts = report['counts']
    require(counts['registry_input'] == 603151 and counts['eligible_main'] == 567876 and counts['included'] == 537901, 'Unexpected frozen population')
    for k in ('registry_input','eligible_main','included','primary_group_classified','type_classified','target_housing_type_classified','mixed_type_recovered'):
        require(counts[k] == evidence['counts'][k], f'Independent count mismatch: {k}')
    print('PASS: Frozen inputs, outputs, repeat and independent verification', flush=True)
    def source(name):
        found = [e['path'] for e in report['inputs'] if Path(e['path']).name == name]
        require(len(found) == 1, f'Ambiguous source: {name}')
        return found[0]
    def rows(rel, cols=None):
        return (row for batch in pq.ParquetFile(safe(root, rel)).iter_batches(batch_size=65536, columns=cols) for row in batch.to_pylist())
    basic = source('molit_seoul_building_basic_cleaned.parquet')
    title = source('molit_seoul_building_title_cleaned.parquet')
    registry = source('building_registry.parquet')
    link = source('registry_navigation_mapping.parquet')
    nav = source('navigation_buildings.parquet')
    master = source('admin_region_master.parquet')
    config = source('building_composition_age.json')
    require(read_json(safe(root, config))['version'] == 'dh065-draft-4', 'Wrong policy version')
    metric_rel, audit_rel = [output_entries[n]['path'] for n in (METRIC, AUDIT)]
    basic_idx = index_rows(rows(basic, ['registry_pk','record_id']), 'registry_pk')
    title_idx = index_rows(rows(title, ['registry_pk','record_id']), 'registry_pk')
    registry_idx = index_rows(rows(registry, ['registry_pk','handled_record_id','basic_record_id','title_record_id']), 'registry_pk')
    link_idx = index_rows(rows(link, ['registry_pk','handled_record_id','basic_record_id','title_record_id','mapping_status','building_mgmt_no']), 'registry_pk')
    nav_idx = index_rows(rows(nav, ['building_mgmt_no','admin_dong_id','admin_reference_status']), 'building_mgmt_no')
    master_idx = index_rows(rows(master, ['admin_dong_id']), 'admin_dong_id')
    require(len(basic_idx) == len(registry_idx) == len(link_idx) == counts['registry_input'], 'Source population mismatch')
    require(basic_idx.keys() == registry_idx.keys() == link_idx.keys() and title_idx.keys() <= basic_idx.keys(), 'Source PK coverage mismatch')
    metric_rows = list(rows(metric_rel, ['handled_record_id','admin_dong_id','housing_type','building_count']))
    metric_ids = {(r['admin_dong_id'], r['housing_type']):r['handled_record_id'] for r in metric_rows}
    require(set(metric_ids) == {(c,k) for c in master_idx for k in TYPES} and len(metric_rows) == len(metric_ids) == 2562
            and len(set(metric_ids.values())) == len(metric_ids) and all(metric_ids.values()), 'Metric identity mismatch')
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix='.review-', dir=destination.parent))
    try:
        fields = ('lineage_id','handled_record_id','output_file','input_file','input_record_id','relation_type')
        schema = pa.schema([(x, pa.string()) for x in fields])
        buffer, edge_counts, actual_counts = [], Counter(), Counter()
        seen_pk, seen_id = set(), set()
        # All record-to-record edges are derived from verified actual source keys.
        with pq.ParquetWriter(tmp/'lineage.parquet', schema, compression='zstd') as writer:
            def edge(out, rid, src, sid, kind):
                # Unique, deterministic edge ID; file-level rule is recorded in manifest.
                require(all(isinstance(x,str) and x for x in (out,rid,src,sid,kind)), 'Missing lineage identifier')
                raw = [out,rid,src,sid,kind]
                edge_id = hashlib.sha256(json.dumps(raw,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
                buffer.append(dict(zip(fields,(edge_id,rid,out,src,sid,kind))))
                edge_counts[kind] += 1
                if len(buffer) >= 32768:
                    writer.write_table(pa.Table.from_pylist(buffer,schema=schema)); buffer.clear()
            for r in metric_rows:
                c,k,rid = r['admin_dong_id'],r['housing_type'],r['handled_record_id']
                edge(metric_rel,rid,master,c,'ADMIN_MASTER')
                if k != 'ALL':
                    edge(metric_rel,rid,metric_rel,metric_ids[c,'ALL'],'REGION_DENOMINATOR')
            cols = ['registry_pk','handled_record_id','basic_record_id','title_record_id','registry_handled_record_id',
                    'link_handled_record_id','building_mgmt_no','navigation_mapping_status','admin_dong_id','region_status',
                    'disposition','housing_type','age_status']
            for r in rows(audit_rel,cols):
                pk,rid = r['registry_pk'],r['handled_record_id']
                require(pk in registry_idx and pk not in seen_pk and rid and rid not in seen_id, 'Audit identity mismatch')
                seen_pk.add(pk); seen_id.add(rid)
                b,t,g,l = basic_idx[pk],title_idx.get(pk),registry_idx[pk],link_idx[pk]
                bid,tid = b['record_id'],t['record_id'] if t else None
                require(r['basic_record_id'] == g['basic_record_id'] == l['basic_record_id'] == bid and
                        r['title_record_id'] == g['title_record_id'] == l['title_record_id'] == tid and
                        r['registry_handled_record_id'] == g['handled_record_id'] and r['link_handled_record_id'] == l['handled_record_id'] and
                        r['navigation_mapping_status'] == l['mapping_status'] and r['building_mgmt_no'] == l['building_mgmt_no'], 'Source lineage identity mismatch')
                edge(audit_rel,rid,basic,bid,'BASIC_RECORD')
                if tid:
                    edge(audit_rel,rid,title,tid,'TITLE_RECORD')
                edge(audit_rel,rid,registry,g['handled_record_id'],'REGISTRY_RECORD')
                edge(audit_rel,rid,link,l['handled_record_id'],'LINK_RECORD')
                if r['age_status'] is not None and l['mapping_status'] == 'MATCHED':
                    n = l['building_mgmt_no']
                    require(n in nav_idx, 'Matched navigation record missing')
                    edge(audit_rel,rid,nav,n,'NAVIGATION_CANDIDATE')
                if r['disposition'] == 'INCLUDED':
                    code,kind = r['admin_dong_id'],r['housing_type']
                    require(code in master_idx and (kind is None or kind in TYPES[1:]), 'Invalid included row')
                    edge(audit_rel,rid,master,code,'ASSIGNED_ADMIN_MASTER')
                    for mid,aid,rel in metric_sources(code,kind,rid,metric_ids):
                        edge(metric_rel,mid,audit_rel,aid,rel)
                        actual_counts[mid] += 1
            if buffer:
                writer.write_table(pa.Table.from_pylist(buffer,schema=schema)); buffer.clear()
        require(seen_pk == basic_idx.keys(), 'Incomplete audit lineage')
        require(all(actual_counts[r['handled_record_id']] == r['building_count'] for r in metric_rows), 'Metric contribution mismatch')
        total_edges = sum(edge_counts.values())
        require(pq.ParquetFile(tmp/'lineage.parquet').metadata.num_rows == total_edges, 'Lineage row count mismatch')
        # Read back and verify stored relation counts, not the entire ancestral raw graph.
        stored = Counter()
        for batch in pq.ParquetFile(tmp/'lineage.parquet').iter_batches(columns=['relation_type'],batch_size=65536):
            stored.update(batch.column(0).to_pylist())
        require(stored == edge_counts, 'Lineage write/read mismatch')
        print(f'PASS: Direct source IDs and metric contributions ({total_edges:,} edges)', flush=True)
        files = {METRIC:first/METRIC,AUDIT:first/AUDIT,'lineage.parquet':tmp/'lineage.parquet'}
        schemas = {n:[dict(column=f.name,type=str(f.type),nullable=f.nullable) for f in pq.read_schema(p)] for n,p in files.items()}
        write_json(tmp/'schema.json',dict(schema_kind='observed_output_schema',files=schemas))
        def xlsx(name, headers, content):
            wb=Workbook(); ws=wb.active; ws.append(headers)
            for r in content: ws.append(r)
            for r in ws.iter_rows():
                for cell in r:
                    if isinstance(cell.value,str): cell.data_type='s'
            ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width=min(80,max(len(str(c.value or '')) for c in col)+4)
            wb.save(tmp/name)
        xlsx('data_dictionary.xlsx',['파일명','컬럼명','자료형','NULL 허용'],
             ((name,f['column'],f['type'],f['nullable']) for name,fs in schemas.items() for f in fs))
        definitions=[
            ('building_count','행정동/유형별 포함 registry_pk 수','ALL은 전체 포함 건축물'),
            ('primary_use_coverage','설정 코드·명칭 일치 / 행정동 유효 주건축물','공식 코드표 정확도 아님; ALL 행만 사용'),
            ('type_share','유형 건수 / OTHER 포함 분류 건수','기존 호환 지표; ALL은 NULL'),
            ('target_housing_type_share','유형 건수 / APARTMENT+MULTI_FAMILY+OFFICETEL+DETACHED','OTHER/ALL은 NULL; 세대수 비율 아님'),
            ('new_ratio','신축 건수 / 유효 승인일 건수','2026-10-31 기준 5주년까지 포함'),
            ('old_ratio','노후 건수 / 유효 승인일 건수','2026-10-31 기준 30주년부터 포함'),
            ('is_mixed_use','혼합 증거 True / 인식 가능하나 증거 없음 False / 불명 NULL','실제 복합용도 부재를 보장하지 않음'),
            ('classification_confidence','규칙 기반 근거 수준','확률 또는 정확도 아님'),
            ('type_aggregation_eligible','유형 규칙 통과 여부','지역 배정 및 서비스 승인과 별개'),
            ('lineage.parquet','직접 소비 레코드 및 집계 기여 연결','원천 raw 전체 계보는 미검증')]
        xlsx('feature_definition.xlsx',['파생 항목','생성 기준','활용 목적 및 제한'],definitions)
        validation=dict(dataset_id=DATASET,run_id=RUN,repeat_id=REPEAT,status='REVIEW_ONLY',policy_status='DRAFT',service_eligible=False,
                        input_integrity='PASS',output_validation='PASS',reproducibility='PASS',direct_lineage_validation='PASS',
                        full_lineage_validation='NOT_RUN',pytest_status='USER_REPORTED_PASS',pytest_passed=609,
                        lineage_rows=total_edges,lineage_relation_counts=dict(edge_counts),counts=counts,blocked_dependencies=list(BLOCKERS))
        write_json(tmp/'validation_report.json',validation)
        (tmp/'handling_report.md').write_text('\n'.join([
            '# DH-065 건축물 구성 및 노후도 핸들링 검토 결과', '',f'- 기준: 2026-10 / {RUN}', '- 정책: dh065-draft-4 (DRAFT), 서비스 사용 불가',
            f'- 모집단: {counts["registry_input"]:,}; 유효 주건축물: {counts["eligible_main"]:,}; 지역 집계: {counts["included"]:,}; 지역 제외: {counts["region_excluded"]:,}',
            f'- 상위 용도 커버리지: {report["primary_use_coverage"]["rate"]:.2%} (설정 기준; 공식 코드 정확도 아님)',
            f'- 기존 유형 커버리지: {report["type_classification_coverage"]:.2%}; 타깃 4유형 비중: {report["target_housing_type_coverage"]:.2%}',
            f'- 복합용도 분류 복구: {counts["mixed_type_recovered"]:,}; 직접 Lineage: {total_edges:,} edges',
            '- 출력 전수 검증 및 반복 SHA-256: PASS; 전체 pytest 609 PASS (사용자 실행 로그 기준)',
            '- 전체 원천 계보 검증: NOT_RUN', '', '## 제한 및 승인 대기', *[f'- {b}' for b in BLOCKERS],
            '- 세대/가구/호수 지표 미제공; 비주거 제외 구성비는 target_housing_type_share 사용.',
            '- 정식 staging 승격, 승인 파일 수정, DB 적재 금지.', '']),encoding='utf-8')
        # Manifest paths are for final package location, never a temporary folder.
        artifact_entries=[]
        for p in sorted(tmp.iterdir()):
            artifact_entries.append(dict(path=(destination/p.name).relative_to(root).as_posix(),sha256=digest(p),bytes=p.stat().st_size))
        write_json(tmp/'manifest.json',dict(dataset_id=DATASET,run_id=RUN,repeat_id=REPEAT,status='REVIEW_ONLY',policy_status='DRAFT',service_eligible=False,
                    inputs=report['inputs'],preview_outputs=list(output_entries.values()),evidence=[entry(root,p) for p in (first/'preview_report.json',repeat/'preview_report.json',evidence_path)],
                    outputs=artifact_entries,lineage_scope='DIRECT_CONSUMED_RECORDS_AND_METRIC_CONTRIBUTIONS',full_lineage_validation='NOT_RUN'))
        require(not destination.exists(),'Review package already exists')
        tmp.rename(destination)
    except BaseException:
        shutil.rmtree(tmp,ignore_errors=True)
        raise
    print(f'REVIEW PACKAGE COMPLETE: {destination}')
    print('SERVICE ELIGIBLE: FALSE; FULL ANCESTRAL LINEAGE: NOT_RUN')


if __name__ == '__main__':
    main()
