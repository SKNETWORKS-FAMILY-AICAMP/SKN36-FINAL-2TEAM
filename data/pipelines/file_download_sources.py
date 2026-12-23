"""Public site adapters for the additional sources. Fail closed on ambiguous controls."""
import csv
import io
import re
import zipfile
from datetime import datetime
from itertools import islice
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from data.pipelines import run_file_downloads as core

BOARD = 'BBSMSTR_000000000052'
ARTICLE = '/frt/bbs/type001/commonSelectBoardArticle.do'
POST = re.compile(r'행정기관\s*\(행정동\).*관할구역\s*\(법정동\).*변경내역')
ARCHIVE = re.compile(r'(?<![\w(])jscode(20\d{6})\.zip(?![\w.])', re.I)


def select_kik(candidates, minimum, today):
    """Select newest effective archive date, not latest publication date."""
    valid = []
    for title, name in candidates:
        match = ARCHIVE.fullmatch(name)
        if not match:
            raise ValueError('KIK_FILENAME_INVALID')
        try:
            version = datetime.strptime(match.group(1), '%Y%m%d').date()
        except ValueError:
            raise ValueError('KIK_DATE_INVALID') from None
        if minimum <= match.group(1) and version <= today:
            valid.append((version, title, name))
    if not valid:
        raise ValueError('KIK_NO_CURRENT_ARCHIVE')
    # Multiple announcements of one file version do not establish equal content.
    newest = max(x[0] for x in valid)
    selected = list(dict.fromkeys((title, name) for v,title,name in valid if v == newest))
    if len(selected) != 1:
        raise ValueError('KIK_AMBIGUOUS_ARCHIVE')
    return selected[0]


def article_page(page, url, title):
    core.open_public_page(page,url)
    link = core.unique(page.get_by_role('link',name=title,exact=True))
    link.click(timeout=15000)
    page.wait_for_url(re.compile(r'/commonSelectBoardArticle\.do(?:;[^?]*)?\?'),timeout=30000)
    core.require_url(page.url, {'www.mois.go.kr'})
    parts=urlsplit(page.url)
    qs=parse_qs(parts.query)
    if parts.path.split(';')[0] != ARTICLE or qs.get('bbsId') != [BOARD] or not re.fullmatch(r'\d+',qs.get('nttId',[''])[0]):
        raise ValueError('KIK_ARTICLE_URL_REJECTED')
    page.get_by_text('첨부파일',exact=True).first.wait_for(state='attached',timeout=20000)


def mois_control(page,row):
    # Inspect every matching announcement on the first list page. If one cannot be
    # inspected, fail rather than silently downloading an older archive.
    links = core.visible(page.get_by_role('link',name=POST))
    titles = list(dict.fromkeys(x.inner_text().strip() for x in links))
    if not 1 <= len(titles) <= 12:
        raise ValueError('KIK_BOARD_LIST_UNEXPECTED')
    found=[]
    for title in titles:
        article_page(page,row['page'],title)
        for link in core.visible(page.get_by_role('link',name=ARCHIVE)):
            match=ARCHIVE.search(link.inner_text())
            if match:
                found.append((title,match.group(0)))
    today=datetime.now(ZoneInfo('Asia/Seoul')).date()
    title,name=select_kik(found,row['min_version'],today)
    article_page(page,row['page'],title)
    button=core.unique(page.get_by_role('link',name=re.compile(re.escape(name)+r'(?![\w.])',re.I)))
    return button,name,{'selection_scope':'first board page; highest eligible attachment date','posts_checked':len(titles)}



def tdata_versions(names, pattern, today):
    """Accept only documented ZIP names; rank by data date, then creation date."""
    candidates = []
    for name in names:
        match = re.fullmatch(pattern, name, re.I)
        if not match:
            continue
        try:
            created, reference = (datetime.strptime(x, '%Y%m%d').date() for x in match.groups())
        except ValueError:
            continue
        if reference <= created <= today:
            candidates.append((reference, created, name))
    if not candidates:
        raise ValueError('TDATA_DATED_ATTACHMENT_NOT_FOUND')
    latest = max(x[:2] for x in candidates)
    selected = [x[2] for x in candidates if x[:2] == latest]
    if len(selected) != 1:
        raise ValueError('TDATA_ATTACHMENT_AMBIGUOUS')
    return selected[0]


def tdata_control(page, row):
    page.get_by_text(row['title'], exact=True).first.wait_for(state='visible', timeout=20000)
    # The official page exposes a file selector and a download button.
    # Do not guess option values or submit login/purpose forms.
    candidates = []
    selects = core.visible(page.locator('select'))
    for select in selects:
        options = select.locator('option:not([disabled])')
        labels = [x.strip() for x in options.all_text_contents()]
        if any(re.fullmatch(row['filename_regex'], x, re.I) for x in labels):
            candidates.append((select, labels))
    if len(candidates) != 1:
        raise core.DownloadValidationError('TDATA_FILE_SELECTOR_UNVERIFIED',
                                           visible_selects=len(selects), matching_selects=len(candidates))
    select, labels = candidates[0]
    name = tdata_versions(labels, row['filename_regex'], datetime.now(ZoneInfo('Asia/Seoul')).date())
    core.safe_name(name,row)
    button = core.unique(page.get_by_role('button', name='다운로드', exact=True))
    select.select_option(label=name,timeout=15000)
    return button, name, {'selection_scope':'documented ZIP filename; latest data date then creation date'}


def validate_subway_archive(path, row):
    # Keep ZIP bytes intact for provenance. No extraction to arbitrary paths.
    with zipfile.ZipFile(path) as z:
        csvs = [x for x in z.infolist() if not x.is_dir() and x.filename.lower().endswith('.csv')]
        if len(csvs) != 1:
            raise ValueError('TDATA_CSV_MEMBER_UNVERIFIED')
        member = csvs[0]
        if not 0 < member.file_size <= 64 * 1024**2:
            raise ValueError('TDATA_CSV_SIZE_UNEXPECTED')
        for encoding in ('utf-8-sig','cp949'):
            try:
                with z.open(member) as raw, io.TextIOWrapper(raw,encoding=encoding,newline='') as stream:
                    rows = list(islice(csv.reader(stream,strict=True),6))
            except UnicodeDecodeError:
                continue
            if len(rows)<2:
                raise ValueError('TDATA_CSV_NO_SAMPLE_ROWS')
            if not set(map(core.norm,row['headers'])).issubset(set(map(core.norm,rows[0]))):
                raise ValueError('TDATA_CSV_HEADER_MISMATCH')
            if any(len(r)!=len(rows[0]) for r in rows[1:]):
                raise ValueError('TDATA_CSV_ROW_WIDTH_MISMATCH')
            return {'sample_rows':len(rows)-1,'columns':len(rows[0]),'encoding':encoding,
                    'scope':'ZIP CRC and CSV sample; CRS and full network coverage unverified'}
    raise ValueError('TDATA_CSV_ENCODING_UNSUPPORTED')

def external_control(page,row):
    # Site DOM could not be inspected remotely. Only exact source/region controls
    # are accepted; no arbitrary first download button or nationwide fallback.
    page.get_by_text(row['title'],exact=False).first.wait_for(state='visible',timeout=20000)
    pattern=re.compile(row['filename_regex'],re.I)
    matches=[]
    for loc in core.visible(page.get_by_role('link',name=re.compile(r'\.csv|\.xlsx',re.I))):
        label=loc.inner_text().strip()
        if pattern.fullmatch(label):
            matches.append((loc,label))
    if len(matches)==1:
        return matches[0][0],matches[0][1],{'selection_scope':'exact attachment name'}
    if len(matches)>1:
        raise ValueError('EXTERNAL_ATTACHMENT_AMBIGUOUS')
    if not row.get('region'):
        # On the dedicated KRIC dataset page, require one explicit Excel control.
        locs=core.visible(page.get_by_role('link',name=re.compile(r'^(?:엑셀|Excel|XLSX)\s*(?:파일\s*)?(?:다운로드|내려받기)$',re.I)))
        if len(locs)!=1:
            raise ValueError('EXTERNAL_CONTROL_UNVERIFIED')
        return locs[0],None,{'selection_scope':'dedicated dataset Excel control'}
    # A table row must contain a distinct region cell and one CSV control.
    rows=[]
    for loc in core.visible(page.get_by_role('row')):
        cells=loc.get_by_role('cell',name=row['region'],exact=True)
        if cells.count()==1:
            rows.append(loc)
    if len(rows)!=1:
        raise ValueError('EXTERNAL_REGION_ROW_UNVERIFIED')
    target=rows[0]
    controls=core.visible(target.locator('a,button').filter(has_text=re.compile(r'^\s*(?:CSV(?:\s*(?:다운로드|내려받기))?|다운로드|내려받기)\s*$',re.I)))
    if len(controls)!=1:
        raise ValueError('EXTERNAL_CONTROL_UNVERIFIED')
    return controls[0],None,{'selection_scope':'exact Seoul table row'}


def browser_file(row,work,download):
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    stage='NAVIGATION'
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            page=browser.new_context(accept_downloads=True,locale='ko-KR').new_page()
            core.open_public_page(page,row['page'])
            stage='ATTACHMENT_SELECTION'
            if row['adapter']=='mois':
                button,expected,info=mois_control(page,row)
            elif row['id']=='seoul_subway_coordinates':
                button,expected,info=tdata_control(page,row)
            else:
                button,expected,info=external_control(page,row)
            if not download:
                return None,{'attachment':expected,**info,'scope':'control only; no file transferred'}
            stage='DOWNLOAD_EVENT'
            with page.expect_download(timeout=120000) as event:
                button.click(timeout=15000)
            item=event.value
            name=core.browser_name(item.suggested_filename,row)
            if expected is not None and expected!=name:
                raise ValueError('ATTACHMENT_VERSION_MISMATCH')
            stage='DOWNLOAD_SAVE'
            path=work/name
            item.save_as(path)
            if item.failure():
                raise ValueError('BROWSER_DOWNLOAD_FAILED')
            return path,{'attachment':name,**info}
        except PlaywrightTimeout:
            raise core.DownloadValidationError('BROWSER_TIMEOUT',stage=stage) from None
        finally:
            browser.close()


def validate_kik(path,row):
    date=re.fullmatch(row['filename_regex'],path.name,re.I).group(1)
    with zipfile.ZipFile(path) as z:
        names=[PurePosixPath(n.replace('\\','/')).name for n in z.namelist()]
    for stem in ('KiKcd_H','KiKcd_B','KiKmix'):
        hits=[n for n in names if re.fullmatch(re.escape(stem)+r'\.'+date+r'(?:\.(?:txt|xlsx))?',n,re.I)]
        if not hits:
            raise ValueError('KIK_MEMBER_VERSION_MISMATCH')
    return {'source_version':date,'scope':'ZIP CRC and three matching member versions; no row schema validation'}


def catalog_versions(text,title):
    # Listing contains both active and 폐쇄말소대장; exact category and type only.
    lines=[re.sub(r'\s+',' ',s).strip() for s in text.splitlines() if s.strip()]
    out=[]
    for i in range(len(lines)-1):
        if lines[i] != '건축물대장':
            continue
        m=re.fullmatch(re.escape(title)+r'\s*\((20\d{2})년\s*(\d{1,2})월\)',lines[i+1])
        if m and 1<=int(m.group(2))<=12:
            out.append(f'{m.group(1)}-{int(m.group(2)):02d}')
    return sorted(set(out),reverse=True)


def catalog_probe(row):
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True)
        try:
            page=browser.new_page(locale='ko-KR')
            core.open_public_page(page,row['page'])
            page.get_by_placeholder('서비스명을 입력해주세요',exact=True).fill(row['title'])
            core.unique(page.get_by_role('button',name='검색',exact=True)).click(timeout=15000)
            page.get_by_text(re.compile(re.escape(row['title'])+r'\s*\(20\d{2}년')).first.wait_for(state='visible',timeout=30000)
            # No download or purpose declaration is submitted by this probe.
            versions=catalog_versions(page.locator('body').inner_text(),row['title'])
            if not versions:
                raise ValueError('BUILDING_CATALOG_ACTIVE_DATASET_NOT_FOUND')
            return {'observed_latest_month':versions[0],'scope':'visible search results only; no download/coverage validation'}
        except PlaywrightTimeout:
            raise core.DownloadValidationError('BROWSER_TIMEOUT',stage='BUILDING_CATALOG') from None
        finally:
            browser.close()
