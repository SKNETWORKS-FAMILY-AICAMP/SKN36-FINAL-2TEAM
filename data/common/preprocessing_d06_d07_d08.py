"""V1.2 source-only preprocessing engine, Python 3.12."""
from __future__ import annotations
import argparse, csv, datetime as dt, fnmatch, hashlib, io, json, math, re, sqlite3, tempfile, unicodedata, zipfile
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from data.configs.preprocessing_d06_d07_d08 import SPECS, GROUPS
from data.common.manifest import new_run_id, file_entry, write_manifest, write_json_atomic, now_kst
from data.common.redaction import redact_text, safe_error

REPO_ROOT=Path(__file__).resolve().parents[2]
DOMAIN_NAMES={'D06':'transport','D07':'amenities','D08':'safety'}
DATASET_DOMAINS={name:DOMAIN_NAMES[group] for group,names in GROUPS.items() for name in names}
BATCH_NAME='d06_d07_d08'

def run_output(storage_root,domain,run_id):
    return Path(storage_root)/'interim'/domain/BATCH_NAME/'runs'/run_id

def run_rejected(storage_root,domain,run_id):
    return Path(storage_root)/'rejected'/domain/BATCH_NAME/'runs'/run_id

def run_metadata(storage_root,run_id):
    return Path(storage_root)/'interim'/'_runs'/BATCH_NAME/run_id

def check_run_id(run_id):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}',run_id):
        raise ValueError('Invalid run ID')
    return run_id


VERSION='1.2.0'
SECRET=re.compile(r'(?i)(service[_-]?key|api[_-]?key|access[_-]?token|authorization|password|secret|token)(\s*[:=]\s*)([^\s&,;]+)')
PROVINCES=('경기','인천','강원','충북','충남','충청','전북','전남','전라','경북','경남','경상','부산','대구','대전','광주','울산','세종','제주')
TRACE=['source_dataset_id','source_file_name','source_record_id','source_row_number','source_locator','source_version','preprocessing_version','quality_status','record_id']
BASE=['region_status','region_code_system','region_code_version','region_code_raw','reference_period','date_precision','address','lat','lon','source_crs','coordinate_status','issues','raw_extra_json','occurrence_no','source_content_hash','origin_timezone','invalid_code_raw_json','facility_id','facility_id_status']
def dump(v): return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(v): return hashlib.sha256(dump(v).encode()).hexdigest()
def sanitize(v):
    if isinstance(v,dict):
        return {str(k):sanitize(x) for k,x in v.items() if not re.fullmatch(r'(?i)service[_-]?key|api[_-]?key|access[_-]?token|authorization|password|secret|token',str(k))}
    if isinstance(v,list): return [sanitize(x) for x in v]
    if isinstance(v,str):
        v=redact_text(SECRET.sub(r'\1\2[REDACTED]',v))
        if v.startswith(('http://','https://')):
            try:
                p=urlsplit(v)
                # Remove credentials and query (may carry credentials); raw source remains unchanged.
                return urlunsplit((p.scheme,p.netloc.rsplit('@',1)[-1],p.path,'',''))
            except ValueError: return '[INVALID_URL]'
    return v
def norm(v):
    if v is None: return None
    if isinstance(v,float) and not math.isfinite(v): return None
    if isinstance(v,(dt.date,dt.datetime)): v=v.isoformat()
    if isinstance(v,float) and v.is_integer(): v=int(v)
    if isinstance(v,(list,dict)): v=dump(sanitize(v))
    s=unicodedata.normalize('NFC',str(v)).strip()
    return sanitize(s) if s else None
def int_value(v):
    if v is None: return None,'NOT_PROVIDED'
    try:
        d=Decimal(v.replace(',',''))
        if not d.is_finite() or d<0 or d!=d.to_integral_value() or d>2**63-1: return None,'INVALID_VALUE'
        return int(d),'VALID'
    except (InvalidOperation,ValueError): return None,'PARSE_FAILED'
def date_value(v,field):
    if v is None: return None,'NOT_PROVIDED'
    try:
        if field=='installed_year':
            if not re.fullmatch(r'\d{4}',v) or int(v)<1: raise ValueError()
            return v,'VALID'
        if field=='installed_month':
            v=re.sub(r'^([0-9]{4})([0-9]{2})$',r'\1-\2',v)
            dt.date.fromisoformat(v+'-01');return v,'VALID'
        v=re.sub(r'^([0-9]{4})([0-9]{2})([0-9]{2})$',r'\1-\2-\3',v)
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}T00:00:00',v): v=v[:10]
        return dt.date.fromisoformat(v).isoformat(),'VALID'
    except ValueError: return None,'PARSE_FAILED'
def coord(v,lo,hi):
    if v is None:return None,'NOT_PROVIDED'
    try:
        n=float(v)
        return (n,'VALID') if math.isfinite(n) and lo<=n<=hi else (None,'INVALID_VALUE')
    except ValueError:return None,'PARSE_FAILED'
def region(s,d):
    mode=s['scope']
    if mode=='unknown':return 'UNVERIFIED'
    if mode=='service':return 'IN_SCOPE'
    if mode=='crime':return 'IN_SCOPE'
    vals=[]
    if mode=='city':vals=[d.get('city_name')]
    elif mode=='medical':vals=[d.get('sido_name'),d.get('address')]
    elif mode=='police':vals=[d.get('sido_code'),d.get('road_address'),d.get('parcel_address')]
    else:vals=[d.get('road_address'),d.get('parcel_address'),d.get('sido_name'),d.get('agency_name')]
    states=set()
    for v in vals:
        if not v:continue
        if v=='11' or v.startswith('서울'):states.add('IN_SCOPE')
        elif v.startswith(PROVINCES) or (mode=='police' and re.fullmatch(r'\d{2}',v)):states.add('OUT_OF_SCOPE')
    if len(states)>1:return 'UNVERIFIED'
    if states:return states.pop()
    return 'IN_SCOPE' if mode=='seoul_file' else 'UNVERIFIED'
def is_int(k):return k.endswith(('_count','_won','_days','_distance_m')) or k in ('stop_sequence','occurrence_no','source_row_number','distance_m')
def is_date(k):return k in ('reference_date','effective_from','opened_date','closed_date','last_inspection_date','installed_month','installed_year')

class Source:
    def __init__(self,path):
        self.path=Path(path)
        self.z=zipfile.ZipFile(path) if self.path.is_file() else None
        self.names=([n for n in self.z.namelist() if not n.endswith('/')] if self.z else [str(p.relative_to(self.path)).replace('\\','/') for p in self.path.rglob('*') if p.is_file()])
        if len(self.names)!=len(set(self.names)): raise ValueError('Duplicate member paths')
    def open(self,n):return self.z.open(n) if self.z else (self.path/n).open('rb')
    def read(self,n):
        with self.open(n) as f:return f.read()
    def sha(self,n):
        h=hashlib.sha256()
        with self.open(n) as f:
            for b in iter(lambda:f.read(2**20),b''):h.update(b)
        return h.hexdigest()
    def match(self,pattern):
        return sorted(n for n in self.names if fnmatch.fnmatch(n,pattern) or fnmatch.fnmatch('/'+n,pattern))
    def close(self):
        if self.z:self.z.close()

def read_rows(src,n,s):
    if n.endswith('.csv'):
        with src.open(n) as f:
            reader=csv.DictReader(io.TextIOWrapper(f,encoding=s.get('encoding','utf-8-sig'),newline=''))
            assert_headers(reader.fieldnames,s,n)
            for i,row in enumerate(reader,1):
                if None in row:raise ValueError(f'Extra CSV values at logical row {i}')
                yield row,i,f'csv:record:{i}'
    elif n.endswith('.xlsx'):
        from openpyxl import load_workbook
        workbook=load_workbook(io.BytesIO(src.read(n)),read_only=True,data_only=True)
        try:
            ws=workbook[s['sheet']]
            rows=ws.iter_rows()
            cols=[norm(c.value) for c in next(rows)]
            assert_headers(cols,s,n)
            for i,cells in enumerate(rows,2):
                values=[str(int(c.value)).zfill(len(c.number_format)) if isinstance(c.value,(int,float)) and re.fullmatch(r'0{2,}',c.number_format or '') and float(c.value).is_integer() else c.value for c in cells]
                if all(v is None for v in values):continue
                row=dict(zip(cols,values))
                # Excel number format is not authoritative for IDs, except explicit zero padding in ID cells.
                yield row,i,f'xlsx:{s["sheet"]}!{i}'
        finally:workbook.close()
    else:
        data=json.loads(src.read(n))
        if isinstance(data,list): root='$'
        else:
            if data['response']['header']['resultCode']!='00':raise ValueError('API response error')
            data=data['response']['body']['items']['item'];root='$.response.body.items.item'
            if isinstance(data,dict):data=[data]
        for i,row in enumerate(data):
            if i==0:assert_headers(list(row),s,n)
            yield row,None,f'{root}[{i}]'

def assert_headers(headers,s,n):
    if headers is None:raise ValueError(f'Missing header: {n}')
    if len(headers)!=len(set(headers)):raise ValueError(f'Duplicate header: {n}')
    missing=set(s['columns'])-set(headers)
    if missing:raise ValueError(f'Missing mapped source fields: {sorted(missing)}')

def api_info(src,n,s):
    summary=n.rsplit('/',1)[0]+'/collection_summary.json'
    if n.endswith('subway_fare_sample.json'):
        body=json.loads(src.read(n))['response']['body']
        return {'complete':False,'sample_only':True,'api_total_count':body.get('totalCount'),'note':'Single route sample, not fare rules'}
    if summary in src.names:
        m=json.loads(src.read(summary))
        if 'culture_kind' in s:
            section=m['facilities'][s['culture_kind']]
            return sanitize({k:section.get(k) for k in ('complete','api_total_count','collected_count','pages_collected','error')}|{'collected_at':m.get('collected_at'),'summary_file':summary})
        return sanitize({k:m.get(k) for k in ('complete','api_total_count','scanned_count','collected_count','seoul_count','pages_collected','last_success_page','collected_at','error')}|{'summary_file':summary,'covered_districts':m.get('quality',{}).get('covered_districts')})
    return {'complete':None,'note':'No independent collection log; file existence alone is not proof of completeness'}

def normalize(row,s,police_crs=None):
    d={target:norm(row.get(raw)) for raw,target in s['columns'].items()}
    issues=[]
    extra={k:norm(v) for k,v in row.items() if k not in s['columns']}
    if s['scope']!='crime' and extra:
        d['raw_extra_json']=dump(sanitize(extra));issues.append('UNMAPPED_SOURCE_FIELDS')
    if 'facility_id' not in d and s['scope']!='crime' and ('management_id'in d or 'facility_name'in d):
        if d.get('management_id') and d.get('agency_code'):d['facility_id']=d['agency_code']+':'+d['management_id']
        else:d['facility_id']=None
    if 'facility_id'in d:d['facility_id_status']='VALID' if d['facility_id'] else 'NOT_PROVIDED'
    # Preserve type and source evidence; no fabricated admin code.
    if 'admin_dong_code_raw' in d:
        d['admin_dong_id']=None;d['admin_dong_id_status']='UNVERIFIED'
        d['region_code_system']='STORE_SOURCE_ADMIN_8_AND_LEGAL_10'
        d['region_code_raw']=dump({k:d.get(k) for k in ('admin_dong_code_raw','legal_dong_code','sido_code','sigungu_code')})
    elif 'hira_sido_code'in d:
        d['region_code_system']='HIRA';d['region_code_raw']=dump({k:d.get(k) for k in ('hira_sido_code','hira_sigungu_code')})
    elif 'city_code_raw'in d:
        d['region_code_system']='MOLIT_BUS_CITY';d['region_code_raw']=d.get('city_code_raw')
    elif 'sido_code'in d:
        d['region_code_system']='SOURCE_LEGAL_REGION';d['region_code_raw']=dump({k:d.get(k) for k in ('sido_code','sigungu_code')})
    elif 'agency_code'in d:
        d['region_code_system']='SOURCE_AGENCY';d['region_code_raw']=d.get('agency_code')
    if 'region_code_system'in d:d['region_code_version']=s.get('reference') or 'UNVERIFIED'
    for k,len_ in [('sido_code',2),('sigungu_code',5),('legal_dong_code',10),('building_mgmt_no',25),('admin_dong_code_raw',8)]:
        if k in d:
            v=d[k];ok=bool(v and re.fullmatch(r'\d{'+str(len_)+r'}',v))
            d[k+'_status']='VALID' if ok else ('INVALID_VALUE' if v else 'NOT_PROVIDED')
            if not ok and v:issues.append(k+':INVALID_VALUE') # raw code retained; do not pad/truncate
            if not ok and k in ('sido_code','sigungu_code','legal_dong_code','building_mgmt_no'):
                if v:
                    previous=json.loads(d.get('invalid_code_raw_json','{}'));previous[k]=v;d['invalid_code_raw_json']=dump(previous)
                d[k]=None
    d['region_status']=region(s,d)
    if d['region_status']=='UNVERIFIED':issues.append('REGION_UNVERIFIED')
    if s['scope']=='unknown':issues.append('NO_ADDRESS_SPATIAL_ASSIGNMENT_DEFERRED')
    d['reference_period']=s.get('reference') if s['scope']!='crime' else None
    if d['reference_period']:d['date_precision']='MONTH' if len(d['reference_period'])==7 else 'DAY'
    if s.get('sample'):issues.append('SAMPLE_ONLY')
    if 'road_address'in d or 'parcel_address'in d:
        d['address']=d.get('road_address') or d.get('parcel_address')
        d['address_type']='ROAD' if d.get('road_address') else ('PARCEL' if d.get('parcel_address') else None)
    for k in list(d):
        if is_int(k):
            v=d[k];d[k],d[k+'_status']=int_value(v)
            if d[k+'_status'] not in ('VALID','NOT_PROVIDED'):issues.append(k+':'+d[k+'_status'])
        elif is_date(k):
            v=d[k];d[k],d[k+'_status']=date_value(v,k)
            if d[k+'_status'] not in ('VALID','NOT_PROVIDED'):issues.append(k+':'+d[k+'_status'])
    for k in ('distance_raw','up_distance_raw','down_distance_raw'):
        if k in d:
            out=k.replace('_raw','_m')
            v=d[k]
            d[out]=None;d[out+'_status']='NOT_PROVIDED' if v is None or v=='-' else 'UNVERIFIED'
            if d[out+'_status']=='UNVERIFIED':issues.append(out+':SOURCE_UNIT_UNVERIFIED')
    if 'lat_raw'in d:
        crs=s['crs'];d['source_crs']=crs
        if crs=='UNVERIFIED_PROJECTED' and not police_crs:
            d['lat']=d['lon']=None;d['lat_status']=d['lon_status']='UNVERIFIED'
        else:
            lat,lon=d['lat_raw'],d['lon_raw']
            if police_crs and crs=='UNVERIFIED_PROJECTED':
                from pyproj import Transformer
                try:
                    lon,lat=Transformer.from_crs(police_crs,'EPSG:4326',always_xy=True).transform(float(lon),float(lat),errcheck=True)
                    lon,lat=str(lon),str(lat);d['source_crs']=police_crs
                except (ValueError,TypeError,RuntimeError):lat=lon=None
            d['lat'],d['lat_status']=coord(lat,-90,90);d['lon'],d['lon_status']=coord(lon,-180,180)
            # South Korea bounding check only for sources with Korean coverage; not a Seoul assignment.
            if d['lat'] is not None and d['lon'] is not None and not (32<=d['lat']<=39 and 123<=d['lon']<=133):
                d['lat']=d['lon']=None;d['lat_status']=d['lon_status']='INVALID_VALUE'
        d['coordinate_status']='VALID' if d['lat_status']==d['lon_status']=='VALID' else 'UNVERIFIED' if 'UNVERIFIED' in (d['lat_status'],d['lon_status']) else 'INCOMPLETE_OR_INVALID'
        if d['coordinate_status']!='VALID':issues.append('COORDINATE_'+d['coordinate_status'])
    if d.get('reference_date'):d['date_precision']='DAY'
    if s['scope']=='crime':issues.append('REFERENCE_PERIOD_UNVERIFIED')
    if s['scope']=='seoul_file' and 'security_lights' in s['pattern']:issues.append('SOURCE_COVERAGE_REVIEW_24_OF_25_DISTRICTS')
    # Contacts: public organization numbers only, dropped from cleaned artifact by default for data minimization.
    if 'phone'in d:d.pop('phone');d['phone_status']='NOT_DISCLOSED' if row.get(next(k for k,v in s['columns'].items() if v=='phone')) else 'NOT_PROVIDED'
    missing=[k for k in s['required'] if d.get(k) is None]
    if missing:issues.extend('REQUIRED:'+k for k in missing)
    return d,issues,missing,extra

def schema_fields(s):
    keys=set(TRACE+BASE+['address_type','admin_dong_id','admin_dong_id_status','lat_status','lon_status','phone_status','region_name','crime_count','crime_count_status','region_level','source_period_raw','distance_m','distance_m_status','up_distance_m','up_distance_m_status','down_distance_m','down_distance_m_status'])
    keys.update(s['columns'].values());keys.discard('phone')
    keys.update(k+'_status' for k in s['columns'].values() if is_int(k) or is_date(k) or k in ('sido_code','sigungu_code','legal_dong_code','building_mgmt_no','admin_dong_code_raw'))
    return sorted(keys)

def write_parquet(path,rows,s,fmt):
    keys=schema_fields(s)
    if fmt=='jsonl':
        with path.open('w',encoding='utf-8') as f:
            for r in rows:f.write(dump(r)+'\n')
        return
    import pyarrow as pa
    import pyarrow.parquet as pq
    schema=pa.schema([(k,pa.int64() if is_int(k) else pa.float64() if k in ('lat','lon') else pa.date32() if k in ('reference_date','effective_from','opened_date','closed_date','last_inspection_date') else pa.string()) for k in keys])
    with pq.ParquetWriter(path,schema,compression='zstd') as out:
        batch=[]
        for r in rows:
            for k in ('reference_date','effective_from','opened_date','closed_date','last_inspection_date'):
                if r.get(k):r[k]=dt.date.fromisoformat(r[k])
            batch.append(r)
            if len(batch)>=10000:out.write_table(pa.Table.from_pylist(batch,schema=schema));batch.clear()
        if batch:out.write_table(pa.Table.from_pylist(batch,schema=schema))

def process(src,name,out,fmt='parquet',police_crs=None,limit=None,*,rejected_out=None,run_id=None,
            source_overrides=None,crime_columns=None):
    s=dict(SPECS[name])
    if source_overrides is not None:
        if name not in {'bus_stops','crime_district','stores','hospitals','pharmacies'} or set(source_overrides)-{'reference','encoding'}:
            raise ValueError('Invalid source metadata override')
        s.update(source_overrides)
    if crime_columns is not None and (name!='crime_district' or len(crime_columns)!=25 or len(set(crime_columns))!=25):
        raise ValueError('Invalid district columns')
    matches=src.match(s['pattern'])
    if len(matches)!=1:raise ValueError(f'{name}: expected exactly one source, found {len(matches)}: {matches}')
    n=matches[0];sha=src.sha(n);api=api_info(src,n,s)
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    final=out/name
    if final.exists():raise FileExistsError(f'Result exists: {final}; choose new run ID')
    reject_final=Path(rejected_out)/name if rejected_out is not None else None
    if reject_final is not None and reject_final.exists():
        raise FileExistsError(f'Rejected result exists: {reject_final}; choose new run ID')
    target=Path(tempfile.mkdtemp(prefix='.'+name+'-',dir=out))
    db=sqlite3.connect(target/'stage.sqlite')
    db.execute('CREATE TABLE records (ord INTEGER PRIMARY KEY, ident TEXT, content TEXT, payload TEXT, disposition TEXT, reasons TEXT)')
    cnt=Counter();missing=Counter();status_counts=Counter();new_fields=set();file_hash=hashlib.sha256()
    try:
        for ordinal,(row,rownum,loc) in enumerate(read_rows(src,n,s),1):
            if limit is not None and ordinal>limit:break
            d,issues,required,extra=normalize(row,s,police_crs)
            new_fields.update(extra if s['scope']!='crime' else [])
            raw_id=[norm(row.get(k)) for k,v in s['columns'].items() if v in s['key']]
            raw_id=dump(raw_id) if raw_id and all(raw_id) else None
            d['source_content_hash']=digest(d)
            identity=digest([name,sha,[d.get(k) for k in s['key']]]) if s['key'] and all(d.get(k) is not None for k in s['key']) else None
            # Without a validated source key, keep equal observations as separate records.
            if not identity:identity=digest([name,sha,loc]);issues.append('NO_VALIDATED_NATURAL_KEY')
            d.update(source_dataset_id=name,source_file_name=n,source_record_id=raw_id,source_row_number=rownum,source_locator=(src.path.name+'!' if src.z else '')+n+'#'+loc,source_version='sha256:'+sha,preprocessing_version=VERSION,record_id=identity,occurrence_no=1)
            disposition='OUT_OF_SCOPE' if d['region_status']=='OUT_OF_SCOPE' else ('REJECTED' if required else 'CANDIDATE')
            if s['scope']=='crime':
                cols=crime_columns if crime_columns is not None else [k for k in row if k=='서울' or k.startswith('서울 ')]
                if not set(cols)<=set(row):
                    raise ValueError('Missing reviewed district column')
                if not cols:raise ValueError('No Seoul public-region columns')
                # One input row, many output cells; retain unknown cell explicitly (no zero imputation).
                d['_crime_cells']={k:norm(row[k]) for k in cols}
                d['source_content_hash']=digest([d['source_content_hash'],d['_crime_cells']])
            if s['scope']=='seoul_file' and d['region_status']=='UNVERIFIED':issues.append('FILE_SCOPE_CONFLICT')
            d['issues']=';'.join(sorted(set(issues))) or None
            d['quality_status']='FAIL' if disposition=='REJECTED' else ('WARNING' if issues or any(v is None for k,v in d.items() if k not in ('issues',)) else 'PASS')
            db.execute('INSERT INTO records VALUES (?,?,?,?,?,?)',(ordinal,identity,d['source_content_hash'],dump(d),disposition,dump(issues)))
            cnt['INPUT']+=1
        db.commit()
        db.execute('CREATE INDEX id_index ON records(ident,disposition,content)')
        # Conflicting same-key rows all quarantine; identical same-key rows preserve one with audit locator.
        db.execute("""UPDATE records SET disposition='CONFLICT' WHERE disposition='CANDIDATE' AND ident IN
            (SELECT ident FROM records WHERE disposition='CANDIDATE' GROUP BY ident HAVING COUNT(DISTINCT content)>1)""")
        db.execute("""UPDATE records SET disposition='DUPLICATE' WHERE disposition='CANDIDATE' AND ord NOT IN
            (SELECT MIN(ord) FROM records WHERE disposition='CANDIDATE' GROUP BY ident)""")
        db.commit()
        rejection=(target/'rejected_records.jsonl').open('w',encoding='utf-8')
        audit=(target/'excluded_records.jsonl').open('w',encoding='utf-8')
        accepted_count=0
        def records():
            nonlocal accepted_count
            for disposition,payload,same_content,occurrence in db.execute('''SELECT disposition,payload,COUNT(*) OVER (PARTITION BY content),
                    ROW_NUMBER() OVER (PARTITION BY content ORDER BY ord) FROM records ORDER BY ord'''):
                d=json.loads(payload)
                if disposition!='CANDIDATE':
                    label='REJECTED' if disposition=='CONFLICT' else disposition
                    cnt[label]+=1
                    if disposition in ('REJECTED','CONFLICT'):
                        d['quality_status']='FAIL'
                        rejection.write(dump({'reason':disposition,'record_id':d['record_id'],'source_locator':d['source_locator'],'reason_codes':(d.get('issues') or '').split(';')})+'\n')
                    else:audit.write(dump({'reason':disposition,'source_locator':d['source_locator'],'record_id':d['record_id']})+'\n')
                    continue
                cnt['ACCEPTED']+=1
                if not s['key'] and same_content>1:
                    d['occurrence_no']=occurrence
                    d['issues']=(d.get('issues') or '')+';SAME_CONTENT_UNVERIFIED_DUPLICATE'
                    d['quality_status']='WARNING'
                cells=d.pop('_crime_cells',None)
                if cells is not None:
                    outputs=[]
                    for region_name,value in cells.items():
                        r=dict(d);r['region_name']=region_name;r['region_level']=s['crime_level']
                        r['crime_count'],r['crime_count_status']=int_value(value)
                        if r['crime_count_status']!='VALID':
                            r['quality_status']='WARNING';r['issues']=(r.get('issues') or '')+';CRIME_COUNT_'+r['crime_count_status']
                        r['source_locator']+=':'+region_name;r['record_id']=digest([r['record_id'],region_name])
                        outputs.append(r)
                else:outputs=[d]
                for r in outputs:
                    accepted_count+=1
                    for k,v in r.items():
                        if v is None:missing[k]+=1
                        if k.endswith('_status'):status_counts[k+':'+str(v)]+=1
                    file_hash.update((dump(r)+'\n').encode())
                    yield r
        try:write_parquet(target/(name+'_cleaned.'+fmt),records(),s,fmt)
        finally:rejection.close();audit.close()
        total=cnt['INPUT'];accepted=cnt['ACCEPTED'];balance=total-sum(cnt[k] for k in ('ACCEPTED','REJECTED','DUPLICATE','OUT_OF_SCOPE'))
        expected=api.get('collected_count') or api.get('seoul_count')
        completeness='UNVERIFIED' if api.get('complete') is None else ('WARNING' if not api['complete'] or (expected is not None and int(expected)!=total) else 'REPORTED_COMPLETE')
        report={'dataset_id':name,'input_records':total,'accepted':accepted,'rejected':cnt['REJECTED'],'duplicate':cnt['DUPLICATE'],'out_of_scope':cnt['OUT_OF_SCOPE'],'output_records':accepted_count,'reconciliation_difference':balance,'retention_pct':100*accepted/total if total else None,'in_scope_retention_pct':100*accepted/(total-cnt['OUT_OF_SCOPE']) if total>cnt['OUT_OF_SCOPE'] else None,'missing_counts':dict(missing),'missing_pct':{k:100*v/accepted_count for k,v in missing.items()} if accepted_count else {},'status_counts':dict(status_counts),'api_completeness':completeness,'logical_output_sha256':file_hash.hexdigest(),'unmapped_source_columns':sorted(new_fields),'limited_test':limit,'approval':'REVIEW_REQUIRED','result':'FAIL' if balance or not accepted else 'WARNING' if cnt['REJECTED'] or completeness!='REPORTED_COMPLETE' or limit or status_counts.get('quality_status:WARNING',0) else 'WARNING','coordinate_valid_pct':100*status_counts.get('coordinate_status:VALID',0)/accepted_count if accepted_count and s.get('crs') else None,'output_warning_count':status_counts.get('quality_status:WARNING',0),'notes':['No automatic publication approval','Source rights/official schema/CRS and privacy must be reviewed','Same input and configuration should yield same logical hash']}
        manifest={'dataset_id':name,'provider':s['provider'],'source_file':n,'source_archive':src.path.name if src.z else None,'source_sha256':sha,'source_version':'sha256:'+sha,'preprocessing_version':VERSION,'processed_at':dt.datetime.now(dt.timezone.utc).isoformat(),'source_reference_period':s.get('reference'),'collection':api,'source_url_status':'REVIEW_REQUIRED','license_status':'REVIEW_REQUIRED','s3_raw_uri':None,'s3_interim_uri':None,'s3_rejected_uri':None,'police_crs_override':police_crs,'source_key_candidate':s['key'],'format':fmt,'limit':limit,'ignored_workbook_sheets':['Sheet1'] if name=='subway_stations' else [],'scope_rule':s['scope']}
        schema={'dataset_id':name,'source_to_standard':[{ 'raw':k,'name':v,'type':'Int64' if is_int(v) else 'Date' if is_date(v) and v not in ('installed_month','installed_year') else 'String','required':v in s['required'],'unit':'KRW' if v.endswith('_won') else 'count' if v.endswith('_count') else None,'key':v in s['key'],'rule':'Phone withheld for review' if v=='phone' else 'NFC trim; blank NULL; invalid optional value status; preserve source locator'} for k,v in s['columns'].items()], 'output_columns':schema_fields(s),'null':'Parquet NULL / JSON null','key_strategy':'snapshot + candidate key; conflicts quarantined; no natural key = source locator','crs':s.get('crs'),'crime_transform':'one source row to one output per Seoul column' if s['scope']=='crime' else None}
        # Store only locators/reason codes in the rejected area. Do not publish latest_success
        # for this legacy snapshot; service approval and source completeness remain pending.
        for filename,obj in [('schema.json',schema),('validation_report.json',report)]:
            write_json_atomic(target/filename,obj)
        if reject_final is not None:
            reject_final.mkdir(parents=True,exist_ok=False)
            for log_name in ('rejected_records.jsonl','excluded_records.jsonl'):
                (target/log_name).replace(reject_final/log_name)
            manifest['rejected_files']=[file_entry(reject_final/f,reject_final) for f in ('rejected_records.jsonl','excluded_records.jsonl')]
        manifest.update(run_id=run_id,finished_at=now_kst(),source_collection_type='LEGACY_SNAPSHOT',
                        status='failed' if report['result']=='FAIL' else 'partial',
                        approval='REVIEW_REQUIRED',service_use_status='BLOCKED_PENDING_REVIEW',
                        pointer_published=False,
                        files=[file_entry(f,target) for f in sorted(target.iterdir()) if f.is_file() and f.name not in ('stage.sqlite','stage.sqlite-journal')])
        write_manifest(target/'manifest.json',manifest)
        db.close();(target/'stage.sqlite').unlink();target.rename(final)
        print(name, dump({k:report[k] for k in ('input_records','accepted','rejected','duplicate','out_of_scope','output_records','result')}),flush=True)
        return report
    except BaseException:
        db.close()
        # Staging is left for debugging; never mislabeled as successful output.
        raise

def excluded_reason(n):
    if n.endswith('collection_summary.json'):return 'COLLECTION_LOG_NOT_DATA'
    if n.endswith('checkpoint.json'):return 'RESUME_CHECKPOINT_NOT_DATA'
    if '/test_' in n:return 'TEST_COLLECTION_NOT_PRODUCTION_SOURCE'
    if '/security_lights/' in n and '/resumed/' not in n:return 'SUPERSEDED_PARTIAL_COLLECTION'
    if '/stores/' in n and n.endswith('.csv') and '서울' not in n:return 'NON_SEOUL_SOURCE_FILE_RETAIN_RAW'
    if ('/cctv/' in n or '/emergency_bells/' in n) and n.endswith('.csv') and '서울특별시' not in n:return 'NON_SEOUL_SOURCE_FILE_RETAIN_RAW'
    if n.endswith('.txt'):return 'SOURCE_DOCUMENTATION_NOT_TABULAR_DATA'
    return 'NOT_SELECTED_OR_NO_REGISTERED_DATASET'

def main(selected=None):
    p=argparse.ArgumentParser(description='Escape Home D06/D07/D08 V1.2 legacy snapshot preprocessing')
    p.add_argument('--input',required=True,help='Original ZIP or extracted raw directory; preserve inner source paths')
    p.add_argument('--storage-root','--output',dest='storage_root',default=str(REPO_ROOT/'data'/'storage'),
                   help='Storage root (contains interim/ and rejected/); not a single dataset output folder')
    p.add_argument('--run-id',help='Unique run identifier; generated if omitted')
    p.add_argument('--dataset',choices=['all',*GROUPS,*SPECS],default=selected or 'all')
    p.add_argument('--format',choices=['parquet','jsonl'],default='parquet')
    p.add_argument('--police-crs',choices=['EPSG:3857'],help='Use only after official CRS confirmation')
    p.add_argument('--limit',type=int,help='Smoke test only; not a complete result')
    args=p.parse_args()
    if args.limit is not None and args.limit<1:p.error('--limit must be positive')
    try:run_id=check_run_id(args.run_id or new_run_id())
    except ValueError as e:p.error(str(e))
    storage=Path(args.storage_root).resolve()
    # Existing repository ignores its data/storage tree. Any other in-repo output
    # is refused so data cannot accidentally be staged for Git.
    allowed=(REPO_ROOT/'data'/'storage').resolve()
    if (storage==REPO_ROOT or REPO_ROOT in storage.parents) and not (storage==allowed or allowed in storage.parents):
        p.error('Use data/storage or an output directory outside the repository')
    meta=run_metadata(storage,run_id)
    meta.mkdir(parents=True,exist_ok=False)
    src=Source(args.input)
    print('run_id:',run_id,flush=True)
    try:
        names=list(SPECS) if args.dataset=='all' else GROUPS.get(args.dataset,[args.dataset])
        results={};errors={}
        for name in names:
            domain=DATASET_DOMAINS[name]
            try:
                result=process(src,name,run_output(storage,domain,run_id),args.format,args.police_crs,args.limit,
                               rejected_out=run_rejected(storage,domain,run_id),run_id=run_id)
                results[name]=result
                if result['result']=='FAIL' and args.limit is None:errors[name]='QUALITY_CHECK_FAILED'
            except Exception as e:errors[name]=sanitize(safe_error(e));print(name,errors[name],flush=True)
        chosen={n for k in names for n in src.match(SPECS[k]['pattern'])}
        inventory={'run_id':run_id,'selected':names,'written':list(results),'errors':errors,
                   'limited_test':args.limit,'approval':'REVIEW_REQUIRED','pointer_published':False,
                   'unprocessed_members':[{'path':n,'reason':excluded_reason(n)} for n in src.names if n not in chosen]}
        write_json_atomic(meta/'run_summary.json',sanitize(inventory))
        print('run_summary:',meta/'run_summary.json',flush=True)
        if errors:raise SystemExit(1)
    finally:src.close()
