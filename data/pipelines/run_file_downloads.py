"""Official file downloader: probe/sample without S3; approved collect publishes immutable bytes."""
import argparse
import csv
import json
import os
import re
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
from uuid import uuid4

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / 'data/configs/download_sources.json'
MAX_BYTES = 4 * 1024**3
HOSTS = {'www.data.go.kr', 'data.seoul.go.kr', 'download.geofabrik.de',
         'www.mois.go.kr', 'data.kric.go.kr', 'www.hub.go.kr', 't-data.seoul.go.kr'}
PHASE4 = {'legal_dong_codes','police_station_addresses','administrative_code_bundle',
          'subway_stations',
          'building_basic','building_title','building_private_common_area'}
PILOTS = {'crime_stats','bus_stops','seoul_bus_routes','stores_package','medical_package','osm','seoul_subway_coordinates'} | PHASE4
EXCLUDED = {'cctv', 'cctv_seoul', 'emergency_bells', 'emergency_bells_seoul'}
# Keep failed adapters for explicit diagnostics, not automatic collection.
AUTOMATION_DEFERRED = {'seoul_bus_routes', 'subway_stations', 'seoul_subway_coordinates'}
VERIFIED_FILES = frozenset({'crime_stats', 'bus_stops', 'stores_package', 'medical_package',
                            'legal_dong_codes', 'police_station_addresses', 'administrative_code_bundle'})
PARTIAL_FILES = frozenset({'osm'})
ADAPTER_HOST = {'portal':'www.data.go.kr','seoul':'data.seoul.go.kr',
                'direct':'download.geofabrik.de','mois':'www.mois.go.kr',
                'catalog':'www.hub.go.kr'}
EXTERNAL_HOST = {'subway_stations':'data.kric.go.kr',
                 'seoul_subway_coordinates':'t-data.seoul.go.kr'}


def norm(s):
    return re.sub(r'\s+', '', str(s or '')).casefold()


def require_url(url, hosts=HOSTS):
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname not in hosts or p.username or p.password or p.port not in (None, 443):
        raise ValueError('Unapproved HTTPS source')
    return url


def load_sources(path=REGISTRY):
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if data['version'] != 1:
        raise ValueError('Invalid registry version')
    rows = {}
    for row in data['datasets']:
        name = row['id']
        if name in rows or name not in PILOTS or not re.fullmatch('[a-z_]+', row['domain']):
            raise ValueError('Unknown or duplicate dataset')
        host = EXTERNAL_HOST.get(name) if row['adapter'] == 'external' else ADAPTER_HOST.get(row['adapter'])
        if not host:
            raise ValueError('Invalid adapter')
        require_url(row['page'], {host})
        if row['adapter'] == 'direct':
            require_url(row['url'], {'download.geofabrik.de'})
        if row['adapter'] not in ('portal','seoul','direct','mois','external','catalog') or row['format'] not in ('csv','xlsx','zip','pbf'):
            raise ValueError('Invalid adapter/format')
        if row['storage_policy'] not in ('allowed','restricted','review_required'):
            raise ValueError('Invalid storage policy')
        re.compile(row['filename_regex'])
        rows[name] = row
    return rows


def approval(row):
    if row['id'] in EXCLUDED or row['id'] in AUTOMATION_DEFERRED:
        raise ValueError('AUTOMATION_EXCLUDED')
    if row['adapter'] == 'catalog':
        raise ValueError('CATALOG_ONLY_COLLECTION_BLOCKED')
    if row['storage_policy'] != 'allowed' or not isinstance(row.get('approval_ref'), str) or not row['approval_ref'].strip():
        raise ValueError('STORAGE_APPROVAL_REQUIRED')


class DownloadValidationError(ValueError):
    """Only controlled diagnostic codes/details may enter the report."""
    def __init__(self, code, **details):
        super().__init__(code)
        self.details = details


def safe_name(name, row):
    if not name or len(name) > 240 or re.search(r'[\\/:*?"<>|\x00-\x1f]', name) or name in ('.','..') or name.endswith((' ','.')):
        raise DownloadValidationError('UNSAFE_FILENAME')
    if not re.fullmatch(row['filename_regex'], name, re.IGNORECASE):
        raise DownloadValidationError('UNEXPECTED_FILENAME', expected_format=row['format'])
    return name


def browser_name(name, row):
    # Some official servers expose an RFC 3986 percent-encoded filename.
    # Decode once only; the same strict filename/format allowlist still applies.
    try:
        return safe_name(name, row)
    except DownloadValidationError as exc:
        if str(exc) != 'UNEXPECTED_FILENAME' or '%' not in name:
            raise
        return safe_name(unquote(name, errors='strict'), row)


def choose_seoul(rows, pattern):
    """Return row index and filename; derive version from the filename, not DOM order."""
    candidates = []
    for i, text in enumerate(rows):
        for name in re.findall(r'[^\s]+\.xlsx', text, flags=re.I):
            m = re.fullmatch(pattern, name, re.I)
            if m:
                date = datetime.strptime(m.group(1), '%Y%m%d').date()
                candidates.append((date, i, name))
    if not candidates:
        raise ValueError('LATEST_ATTACHMENT_NOT_FOUND')
    latest = max(c[0] for c in candidates)
    selected = [c for c in candidates if c[0] == latest]
    if len(selected) != 1:
        raise ValueError('AMBIGUOUS_LATEST_ATTACHMENT')
    return selected[0][1:]


def visible(loc):
    return [loc.nth(i) for i in range(loc.count()) if loc.nth(i).is_visible()]


def unique(loc):
    found = visible(loc)
    if len(found) != 1:
        raise ValueError('DOWNLOAD_CONTROL_MISSING_OR_AMBIGUOUS')
    return found[0]


def open_public_page(page, url, sleep=time.sleep):
    # Retry transient upstream failures only. Never retry 401/403/429 here.
    for attempt in range(3):
        try:
            response = page.goto(url, wait_until='domcontentloaded', timeout=60000)
        except Exception as exc:
            if type(exc).__name__ != 'TimeoutError':
                raise
            if attempt < 2:
                sleep(2 ** (attempt + 1))
                continue
            raise DownloadValidationError('PAGE_NAVIGATION_TIMEOUT') from None
        require_url(page.url, {urlsplit(url).hostname})
        status = response.status if response is not None else None
        if status in (502, 503, 504) and attempt < 2:
            sleep(2 ** (attempt + 1))
            continue
        if status is None or status >= 400:
            raise ValueError(f'PAGE_HTTP_{status if status is not None else "UNKNOWN"}')
        return


def browser_file(row, work, download):
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        stage = 'BROWSER_CONTEXT'
        try:
            context = browser.new_context(accept_downloads=True, locale='ko-KR')
            page = context.new_page()
            stage = 'PAGE_NAVIGATION'
            open_public_page(page, row['page'])
            if row['adapter'] == 'portal':
                stage = 'PORTAL_TITLE'
                page.get_by_text(row['title'], exact=False).first.wait_for(state='attached', timeout=20000)
                stage = 'DOWNLOAD_CONTROL'
                # Use the portal's public file-download control, not guessed private endpoints.
                button = unique(page.locator('[onclick*="fn_fileDataDown"], [href*="fn_fileDataDown"]'))
                expected = None
            else:
                stage = 'SEOUL_ATTACHMENT_ROWS'
                table = page.locator('tr:visible').filter(has_text=re.compile(r'서울시버스노선별정류소정보'))
                table.first.wait_for(state='visible', timeout=45000)
                index, expected = choose_seoul(table.all_inner_texts(), row['filename_regex'])
                line = table.nth(index)
                stage = 'DOWNLOAD_CONTROL'
                controls = line.locator('a, button').filter(has_text=re.compile(r'다운로드|내려받기'))
                if not visible(controls):
                    controls = line.locator('a[title*="다운로드"],a[title*="내려받기"],button[title*="다운로드"],button[title*="내려받기"],a[onclick*="down" i],button[onclick*="down" i]')
                button = unique(controls)
            if not download:
                return None, {'attachment': expected, 'scope':'public download control located; no file transferred'}
            stage = 'DOWNLOAD_EVENT'
            with page.expect_download(timeout=120000) as event:
                stage = 'DOWNLOAD_CLICK'
                button.click(timeout=15000)
                stage = 'DOWNLOAD_EVENT'
            item = event.value
            name = browser_name(item.suggested_filename, row)
            if expected is not None and name != expected:
                raise ValueError('Downloaded filename differs from selected version')
            path = work / name
            stage = 'DOWNLOAD_SAVE'
            item.save_as(path)
            if item.failure():
                raise ValueError('BROWSER_DOWNLOAD_FAILED')
            return path, {'attachment':name}
        except PlaywrightTimeout:
            raise DownloadValidationError('BROWSER_TIMEOUT', stage=stage) from None
        finally:
            browser.close()


def pbf_prefix(data):
    if len(data) < 16 or b'OSMHeader' not in data[:256] or not 0 < int.from_bytes(data[:4], 'big') <= 65536:
        raise ValueError('Invalid OSM PBF header')


def osm_url(url):
    try:
        require_url(url, {'download.geofabrik.de'})
        parts = urlsplit(url)
    except ValueError:
        raise DownloadValidationError('OSM_REDIRECT_TARGET_REJECTED', category='HOST_OR_SCHEME') from None
    if parts.query or parts.fragment:
        raise DownloadValidationError('OSM_REDIRECT_TARGET_REJECTED', category='QUERY_OR_FRAGMENT')
    if not re.fullmatch(
        r'/asia/(?:south-korea/)?south-korea-(?:latest|[0-9]{6})\.osm\.pbf', parts.path
    ):
        raise DownloadValidationError('OSM_REDIRECT_TARGET_REJECTED', category='PATH')
    return url


def direct_file(row, work, download):
    url = osm_url(row['url'])
    headers = {'Accept-Encoding':'identity'}
    if not download:
        headers['Range'] = 'bytes=0-65535'
    visited = set()
    for _ in range(4):
        if url in visited:
            raise ValueError('OSM_REDIRECT_LOOP')
        visited.add(url)
        with requests.get(url, headers=headers, stream=True, timeout=(15,90), allow_redirects=False) as res:
            if res.status_code in (301,302,303,307,308):
                location = res.headers.get('Location')
                if not location:
                    raise ValueError('OSM_REDIRECT_LOCATION_MISSING')
                url = osm_url(urljoin(url, location))
                continue
            if res.status_code != (200 if download else 206):
                raise ValueError(f'DOWNLOAD_HTTP_{res.status_code}')
            if res.headers.get('Content-Encoding','identity').lower() != 'identity':
                raise ValueError('Unexpected HTTP content encoding')
            name = safe_name(Path(urlsplit(url).path).name, row)
            info = {'etag':res.headers.get('ETag'), 'last_modified':res.headers.get('Last-Modified'), 'attachment':name, 'redirect_count':len(visited)-1}
            if not download:
                match = re.fullmatch(r'bytes 0-(\d+)/(\d+)', res.headers.get('Content-Range',''))
                if not match or int(match[1]) >= 65536 or int(match[2]) <= int(match[1]):
                    raise ValueError('Invalid bounded range response')
                data = res.raw.read(int(match[1])+1)
                if len(data) != int(match[1])+1:
                    raise ValueError('Incomplete range')
                pbf_prefix(data)
                return None, {**info,'sample_bytes':len(data),'source_bytes':int(match[2]),'scope':'PBF header only'}
            path = work / name
            expected = int(res.headers.get('Content-Length') or 0)
            if expected > MAX_BYTES:
                raise ValueError('File exceeds current single PUT limit')
            size = 0
            with path.open('wb') as f:
                for chunk in res.iter_content(1024*1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError('File exceeds current single PUT limit')
                    f.write(chunk)
            if expected and expected != size:
                raise ValueError('Incomplete HTTP download')
            return path, info
    raise ValueError('OSM_REDIRECT_LIMIT')


def inspect_file(path, row):
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError('Empty or oversized file')
    with path.open('rb') as f:
        prefix = f.read(256)
    fmt = row['format']
    if fmt == 'csv':
        result = None
        for encoding in ('utf-8-sig','cp949'):
            try:
                with path.open(encoding=encoding, newline='') as f:
                    rows = list(islice(csv.reader(f, strict=True), 6))
                if len(rows) < 2:
                    raise DownloadValidationError('CSV_NO_SAMPLE_ROWS', encoding=encoding)
                missing = [h for h in row['headers'] if norm(h) not in set(map(norm,rows[0]))]
                if missing:
                    raise DownloadValidationError('CSV_HEADER_MISMATCH', encoding=encoding, missing_headers=missing, observed_columns=len(rows[0]))
                if any(len(r)!=len(rows[0]) for r in rows[1:]):
                    raise DownloadValidationError('CSV_ROW_WIDTH_MISMATCH', encoding=encoding, expected_columns=len(rows[0]))
                result = {'sample_rows':len(rows)-1,'columns':len(rows[0]),'encoding':encoding}
                break
            except UnicodeDecodeError:
                continue
        if result is None:
            raise DownloadValidationError('CSV_ENCODING_UNSUPPORTED')
    elif fmt in ('zip','xlsx'):
        if not zipfile.is_zipfile(path):
            raise ValueError('Invalid ZIP/XLSX signature')
        with zipfile.ZipFile(path) as z:
            members = [i for i in z.infolist() if not i.is_dir()]
            if not members or len(members)>50000 or sum(i.file_size for i in members)>40*1024**3:
                raise ValueError('Archive limits exceeded')
            if any(i.flag_bits & 1 for i in members):
                raise ValueError('Encrypted archive')
            names = [i.filename for i in members]
            if fmt == 'xlsx' and ('xl/workbook.xml' not in names or '[Content_Types].xml' not in names):
                raise ValueError('Not an XLSX workbook')
            for pattern in row.get('member_patterns',[]):
                if not any(re.search(pattern,n,re.I) for n in names):
                    raise ValueError('Expected archive member missing')
            if z.testzip() is not None:
                raise ValueError('Archive CRC failed')
        if fmt == 'xlsx':
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True, data_only=True)
            try:
                rows = [r for r in islice(book.active.iter_rows(values_only=True),6) if any(v is not None for v in r)]
                if len(rows)<2 or not set(map(norm,row.get('headers',[]))).issubset(set(map(norm,rows[0]))):
                    raise ValueError('Workbook header/sample mismatch')
                result = {'sample_rows':len(rows)-1,'columns':len(rows[0]),'archive_crc':'PASS'}
            finally:
                book.close()
        else:
            result = {'members':len(members),'archive_crc':'PASS'}
    else:
        pbf_prefix(prefix)
        result = {'scope':'PBF header validation only'}
    return {'bytes':size,**result}


def publish(row, path, info, validation, work):
    import boto3
    from botocore.config import Config
    from data.pipelines.raw_storage import RawStorage, digest
    approval(row)
    session = boto3.Session(region_name=os.getenv('AWS_REGION') or os.getenv('AWS_DEFAULT_REGION') or 'ap-northeast-2')
    storage = RawStorage(session.client('s3',config=Config(retries={'mode':'standard','max_attempts':4})),os.getenv('S3_RAW_BUCKET',''),os.getenv('S3_RAW_BUCKET_OWNER',''))
    storage.check()
    sha,size = digest(path)
    prefix = f"raw/{row['domain']}/{row['id']}"
    key = f'{prefix}/objects/{sha}/{path.name}'
    outcome = storage.put(key,path,sha,size)
    run = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+uuid4().hex
    manifest = dict(dataset_id=row['id'],run_id=run,mode='file_download',status='RAW_STORED',service_eligible=False,created_at=datetime.now(timezone.utc).isoformat(),source_url=row['page'],provider=row['provider'],storage_approval_ref=row['approval_ref'],source_validation=validation,source_metadata=info,files=[dict(key=key,sha256=sha,bytes=size)])
    m = work/'manifest.json'
    m.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    mkey = f'{prefix}/runs/{run}/manifest.json'
    storage.put(mkey,m,*digest(m))
    return {'object_status':outcome,'manifest':mkey}


def run(row, mode, work, full_sample=False):
    if row['id'] in EXCLUDED:
        raise ValueError('PROJECT_SCOPE_EXCLUDED')
    if mode == 'collect':
        approval(row)
    download = mode == 'collect' or (mode == 'sample' and (not row['large'] or full_sample))
    if row['adapter'] in ('mois','external','catalog'):
        from data.pipelines import file_download_sources as extended
        if row['adapter']=='catalog':
            return 'CATALOG_PASS', extended.catalog_probe(row)
        path, info = extended.browser_file(row,work,download)
    elif row['adapter']=='direct':
        path, info = direct_file(row,work,download)
    else:
        path, info = browser_file(row,work,download)
    if path is None:
        return ('RANGE_PASS' if row['adapter']=='direct' else 'PROBE_PASS'),info
    validation = inspect_file(path,row)
    if row['adapter']=='mois':
        validation.update(extended.validate_kik(path,row))
    if row['id']=='seoul_subway_coordinates':
        validation.update(extended.validate_subway_archive(path,row))
    if mode=='collect':
        return 'RAW_STORED',{**validation,**publish(row,path,info,validation,work)}
    return 'SAMPLE_PASS', {**validation,**info}


def failure_details(exc):
    # Never include uncontrolled exception messages or downloaded record values.
    detail = {'error_type': type(exc).__name__}
    if isinstance(exc, DownloadValidationError):
        detail.update(reason=str(exc), **exc.details)
    elif isinstance(exc, ValueError):
        codes = {
            'Unapproved HTTPS source': 'SOURCE_URL_REJECTED',
            'Downloaded filename differs from selected version': 'ATTACHMENT_VERSION_MISMATCH',
            'Unexpected HTTP content encoding': 'HTTP_ENCODING_MISMATCH',
            'Invalid bounded range response': 'RANGE_RESPONSE_INVALID',
            'Incomplete range': 'RANGE_INCOMPLETE',
            'Invalid OSM PBF header': 'PBF_HEADER_INVALID',
            'Empty or oversized file': 'FILE_SIZE_INVALID',
            'File exceeds current single PUT limit': 'FILE_TOO_LARGE',
            'Incomplete HTTP download': 'DOWNLOAD_INCOMPLETE',
            'Invalid ZIP/XLSX signature': 'ARCHIVE_SIGNATURE_INVALID',
            'Archive limits exceeded': 'ARCHIVE_LIMIT_EXCEEDED',
            'Encrypted archive': 'ARCHIVE_ENCRYPTED',
            'Not an XLSX workbook': 'XLSX_STRUCTURE_INVALID',
            'Expected archive member missing': 'ARCHIVE_MEMBER_MISSING',
            'Archive CRC failed': 'ARCHIVE_CRC_FAILED',
            'Workbook header/sample mismatch': 'XLSX_HEADER_MISMATCH',
        }
        code = codes.get(str(exc))
        if code or re.fullmatch(r'[A-Z_0-9]+', str(exc)):
            detail['reason'] = code or str(exc)
    elif isinstance(exc, csv.Error):
        detail['reason'] = 'CSV_PARSE_ERROR'
    return detail


def default_ids(sources, phase4=False):
    eligible = VERIFIED_FILES | PARTIAL_FILES
    return [name for name in sources if name in eligible and (not phase4 or name in PHASE4)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['probe','sample','collect'])
    parser.add_argument('--dataset',action='append')
    parser.add_argument('--phase4',action='store_true',help='Select validated Phase 4 sources only')
    parser.add_argument('--full-sample',action='store_true',help='Explicitly download large samples (no S3)')
    parser.add_argument('--allow-large',action='store_true',help='Allow a full large-file collection')
    parser.add_argument('--report',type=Path,required=True)
    args = parser.parse_args()
    sources = load_sources()
    if args.phase4 and args.dataset:
        parser.error('--phase4 cannot be combined with --dataset')
    ids = args.dataset or default_ids(sources, args.phase4)
    if any(i not in sources for i in ids) or len(set(ids))!=len(ids):
        parser.error('Unknown or duplicate dataset')
    if args.mode=='collect' and not args.dataset:
        parser.error('collect requires explicit dataset selection')
    if args.mode=='collect' and any(sources[i]['large'] for i in ids) and not args.allow_large:
        parser.error('large collect requires --allow-large')
    load_dotenv(ROOT/'.env',override=False)
    results=[]
    for name in ids:
        try:
            with tempfile.TemporaryDirectory(prefix='eh-download-') as tmp:
                status,detail=run(sources[name],args.mode,Path(tmp),args.full_sample)
        except Exception as exc:
            status='FAIL'
            detail=failure_details(exc)
        results.append({'dataset_id':name,'status':status,**detail})
        print(f'{name}: {status} | {json.dumps(detail,ensure_ascii=False)}',flush=True)
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps({'mode':args.mode,'results':results},ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'REPORT: {args.report}')
    return int(any(r['status']=='FAIL' for r in results))


if __name__=='__main__':
    # Keep one canonical module instance for adapter exception types.
    from data.pipelines.run_file_downloads import main as canonical_main
    raise SystemExit(canonical_main())
