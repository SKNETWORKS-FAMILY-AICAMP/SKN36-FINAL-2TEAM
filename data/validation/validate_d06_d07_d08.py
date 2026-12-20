"""Independent validation of generated output, no publication/DB upload."""
import argparse,json,re
from pathlib import Path
from collections import Counter
from data.configs.preprocessing_d06_d07_d08 import SPECS
from data.common.preprocessing_d06_d07_d08 import TRACE,is_int,REPO_ROOT,DOMAIN_NAMES,DATASET_DOMAINS,run_output,run_rejected,run_metadata,check_run_id
from data.common.manifest import verify_files,write_json_atomic

def validate(directory):
    base=Path(directory);checks={}
    for report_path in sorted(base.glob('*/validation_report.json')):
        ds=report_path.parent.name
        s=SPECS[ds];r=json.loads(report_path.read_text(encoding='utf-8'))
        m=json.loads((report_path.parent/'manifest.json').read_text(encoding='utf-8'))
        path=report_path.parent/(ds+'_cleaned.'+m['format'])
        issues=Counter();seen=set();count=0
        if m.get('files') and verify_files(report_path.parent,m['files']):issues['manifest_file_integrity']+=1
        if m['format']=='parquet':
            import pyarrow as pa
            import pyarrow.parquet as pq
            f=pq.ParquetFile(path)
            for k in TRACE:
                if k not in f.schema_arrow.names:issues['missing_trace_column']+=1
            if ds in ('cctv','emergency_bells','security_lights') and 'facility_id' not in f.schema_arrow.names:issues['missing_facility_id_column']+=1
            for k in f.schema_arrow.names:
                if is_int(k) and not pa.types.is_int64(f.schema_arrow.field(k).type):issues['wrong_integer_type']+=1
            batches=(b.to_pylist() for b in f.iter_batches(batch_size=10000))
        else:
            def read():
                with path.open(encoding='utf-8') as f:
                    for line in f:yield [json.loads(line)]
            batches=read()
        for batch in batches:
            for row in batch:
                count+=1
                key=row.get('record_id')
                if not key or key in seen:issues['duplicate_or_missing_record_id']+=1
                seen.add(key)
                for k in ('source_dataset_id','source_file_name','source_locator','source_version','preprocessing_version','quality_status'):
                    if not row.get(k):issues['missing_trace_value']+=1
                for k in s['required']:
                    if row.get(k) is None:issues['missing_required_value']+=1
                if row.get('region_status')=='OUT_OF_SCOPE':issues['out_of_scope_in_output']+=1
                for k,bounds in [('lat',(-90,90)),('lon',(-180,180))]:
                    v=row.get(k)
                    if v is not None and not bounds[0]<=v<=bounds[1]:issues['invalid_coordinate']+=1
                for k,v in row.items():
                    if v is not None and is_int(k) and (not isinstance(v,int) or v<0):issues['invalid_integer']+=1
        if count!=r['output_records']:issues['output_count_difference']+=1
        if r['input_records']!=sum(r[k] for k in ('accepted','duplicate','rejected','out_of_scope')):issues['input_count_difference']+=1
        if s['scope']!='crime' and count!=r['accepted']:issues['accepted_output_difference']+=1
        checks[ds]={'structural_result':'FAIL' if issues else 'PASS','rows_checked':count,'issues':dict(issues),'approval':'REVIEW_REQUIRED'}
    if not checks:raise ValueError('No completed result folders')
    return checks

def validate_run(storage_root,run_id):
    run_id=check_run_id(run_id)
    base=run_metadata(storage_root,run_id)
    summary=json.loads((base/'run_summary.json').read_text(encoding='utf-8'))
    checks={}
    for domain in DOMAIN_NAMES.values():
        folder=run_output(storage_root,domain,run_id)
        if any(folder.glob('*/validation_report.json')):
            checks.update(validate(folder))
    for name in summary['written']:
        if name not in checks:continue
        domain=DATASET_DOMAINS[name]
        m=json.loads((run_output(storage_root,domain,run_id)/name/'manifest.json').read_text(encoding='utf-8'))
        rejected=run_rejected(storage_root,domain,run_id)/name
        if not m.get('rejected_files') or verify_files(rejected,m['rejected_files']):
            checks[name]['structural_result']='FAIL'
            checks[name]['issues']['rejected_file_integrity']=1
        if m.get('run_id')!=run_id:
            checks[name]['structural_result']='FAIL'
            checks[name]['issues']['run_id_mismatch']=1
    for name in summary['selected']:
        if name not in checks:
            checks[name]={'structural_result':'FAIL','rows_checked':0,'issues':{'missing_output':1},'approval':'REVIEW_REQUIRED'}
    for name in summary['errors']:
        if name in checks:
            checks[name]['structural_result']='FAIL'
            checks[name]['issues']['run_error']=1
    return checks

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--storage-root',default=str(REPO_ROOT/'data'/'storage'))
    p.add_argument('--run-id',required=True)
    args=p.parse_args()
    checks=validate_run(args.storage_root,args.run_id)
    result=run_metadata(args.storage_root,args.run_id)/'independent_validation.json'
    write_json_atomic(result,checks)
    for k,v in checks.items():print(k,v)
    raise SystemExit(any(v['structural_result']=='FAIL' for v in checks.values()))
