"""One verified culture endpoint or one rental type per isolated collection run.
Reuse repository collector functions; never run the legacy nationwide batch main.
"""
import csv
import hashlib
import importlib.util
import json
import os
import re
import sys
from datetime import date, timedelta, timezone
from pathlib import Path

CULTURE = ('performingplace', 'artgallery', 'museum', 'hall', 'library')
RTMS = ('Apt', 'RH', 'SH', 'Offi')
# Seoul's 25 district-level legal codes (LAWD_CD). Explicit scope, not 수도권.
SEOUL = ('11110','11140','11170','11200','11215','11230','11260','11290',
         '11305','11320','11350','11380','11410','11440','11470','11500',
         '11530','11545','11560','11590','11620','11650','11680','11710','11740')
KST = timezone(timedelta(hours=9))


def months(reference):
    """Three completed calendar months, oldest first."""
    end = reference.year * 12 + reference.month - 1
    return [f'{i//12:04d}{i%12+1:02d}' for i in range(end-3, end)]


def selected_months(reference, requested=None):
    """Explicit historical months, or the normal rolling three-month window."""
    if requested is None:
        return months(reference)
    values = list(requested)
    if not 1 <= len(values) <= 12 or len(set(values)) != len(values):
        raise ValueError('INVALID_HISTORICAL_MONTHS')
    current = reference.strftime('%Y%m')
    if any(not isinstance(v, str) or not re.fullmatch(r'20[0-9]{2}(0[1-9]|1[0-2])', v)
           or v >= current for v in values):
        raise ValueError('INVALID_HISTORICAL_MONTHS')
    return sorted(values)


def entry(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    return {'path': path.name, 'sha256': h.hexdigest(), 'bytes': path.stat().st_size}


def write_json(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def collect_culture(m, endpoint, out):
    m.TEST_MODE = False
    m.PAGE_SIZE = 100
    records = []
    stats = dict(api_total_count=None, pages_collected=0, complete=False)
    try:
        m.collect_facilities(endpoint, records, stats)
    finally:
        m.SESSION.close()
    if (stats['complete'] is not True or type(stats['api_total_count']) is not int
            or stats['api_total_count'] != len(records)
            or not all(isinstance(r, dict) and r for r in records)):
        raise ValueError('CULTURE_INCOMPLETE')
    target = out / f'{endpoint}.json'
    write_json(target, records)
    return [target], {'scope': 'national', 'total_count': len(records), 'pages': stats['pages_collected']}


def collect_rent(m, service, out, reference, requested=None, diagnostic=None):
    # One service-level call cap across all selected months.
    client = m.Client(os.environ['MOLIT_API_KEY'], 1000)
    files, coverage = [], {}
    for month in selected_months(reference, requested):
        if diagnostic is not None:
            diagnostic.update(stage="RTMS_PARTITION", month=month, district=None)
        target = out / f'rtms_{service}_{month}.csv'
        counts = {}
        with target.open('x', encoding='utf-8-sig', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(m.HEADER)
            for district in SEOUL:
                if diagnostic is not None:
                    diagnostic.update(district=district)
                rows = m.collect_partition(client, month, district, service, 500)
                for row in rows:
                    if (row.get('sggCd','').strip() != district
                            or row.get('dealYear','').strip() != month[:4]
                            or row.get('dealMonth','').strip().zfill(2) != month[4:]):
                        raise ValueError('RTMS_PARTITION_MISMATCH')
                    extra = {k:v for k,v in row.items() if k not in m.FIELDS}
                    writer.writerow((month, district, m.SERVICES[service],
                                     *(row.get(field, '') for field in m.FIELDS),
                                     json.dumps(extra, ensure_ascii=False) if extra else ''))
                counts[district] = len(rows)
        files.append(target)
        coverage[month] = counts
    return files, {'scope': 'seoul', 'reference_date': reference.isoformat(),
                   'service': service, 'partitions': coverage,
                   'header': list(m.HEADER), 'housing_type': m.SERVICES[service]}


def run(name, script, out, reference, requested=None, diagnostic=None):
    if requested is not None and name not in {f'rtms_{n}' for n in RTMS}:
        raise ValueError('MONTHS_ONLY_FOR_RTMS')
    if requested is not None:
        selected_months(reference, requested)
    out.mkdir(parents=True, exist_ok=False)
    spec = importlib.util.spec_from_file_location('source_collector', script)
    module = importlib.util.module_from_spec(spec)
    if diagnostic is not None:
        diagnostic.update(stage="IMPORT_COLLECTOR")
    spec.loader.exec_module(module)
    if diagnostic is not None:
        diagnostic.update(stage="COLLECT")
    if name.startswith('culture_') and name[8:] in CULTURE:
        paths, metadata = collect_culture(module, name[8:], out)
    elif name.startswith('rtms_') and name[5:] in RTMS:
        paths, metadata = collect_rent(module, name[5:], out, reference, requested, diagnostic)
    else:
        raise ValueError('UNKNOWN_API_DATASET')
    if diagnostic is not None:
        diagnostic.update(stage="MANIFEST", month=None, district=None)
    # No success marker until every requested partition has been collected.
    write_json(out / 'manifest.json', {'dataset_id': name, 'status': 'success',
                                     'files': [entry(p) for p in paths], **metadata})


# Only fixed diagnostic tokens may leave the isolated subprocess. Never log str(exc).
ERROR_TYPES = frozenset({"CollectionError", "DailyLimit", "RetryableError", "PageSizeError",
                         "ValueError", "KeyError", "TypeError", "RuntimeError", "OSError",
                         "ModuleNotFoundError", "ImportError", "PermissionError", "TimeoutError"})
STAGES = frozenset({"SETUP", "IMPORT_COLLECTOR", "COLLECT", "RTMS_PARTITION", "MANIFEST"})
REASONS = frozenset({"UPSTREAM_DAILY_LIMIT", "LOCAL_DAILY_LIMIT", "DAILY_LIMIT_UNKNOWN",
                     "UPSTREAM_API_ERROR", "UPSTREAM_RETRY_EXHAUSTED", "UPSTREAM_RESPONSE_INVALID",
                     "NETWORK_FAILURE", "PAGE_METADATA_MISMATCH", "PAGE_ROW_COUNT_MISMATCH",
                     "PARTITION_MISMATCH", "PAGE_TOTAL_CHANGED", "PAGE_SIZE_ERROR", "UNCLASSIFIED"})


def classify_failure(exc, context):
    kind = type(exc).__name__
    kind = kind if kind in ERROR_TYPES else "OTHER"
    reason = "UNCLASSIFIED"
    code = None
    message = str(exc)
    if kind == "DailyLimit":
        if "일일 호출 한도 초과(22)" in message:
            reason, code = "UPSTREAM_DAILY_LIMIT", "22"
        elif "이번 실행 호출 상한" in message:
            reason = "LOCAL_DAILY_LIMIT"
        else:
            reason = "DAILY_LIMIT_UNKNOWN"
    elif kind in {"CollectionError", "RetryableError"}:
        patterns = (
            (r"공식 API가 요청을 처리하지 못했습니다\(([0-9]{1,3}|HTTP [0-9]{3})\)\.", "UPSTREAM_API_ERROR"),
            (r"공식 API의 일시적 오류가 반복되었습니다\(([0-9]{1,3}|HTTP [0-9]{3})\)\.", "UPSTREAM_RETRY_EXHAUSTED"),
            (r"공식 API 응답을 읽을 수 없습니다\(HTTP ([0-9]{3})\)\.", "UPSTREAM_RESPONSE_INVALID"),
            (r"공식 API가 HTTP ([0-9]{3})를 반환했습니다\.", "UPSTREAM_RETRY_EXHAUSTED"),
        )
        for pattern, label in patterns:
            match = re.fullmatch(pattern, message)
            if match:
                reason, code = label, match.group(1)
                break
        else:
            reason = {
                "공식 API와 통신하지 못했습니다.": "NETWORK_FAILURE",
                "응답에서 페이지 정보를 확인할 수 없습니다.": "PAGE_METADATA_MISMATCH",
                "요청과 응답의 페이지 정보가 일치하지 않습니다.": "PAGE_METADATA_MISMATCH",
                "응답의 거래 행 수가 페이지 정보와 일치하지 않습니다.": "PAGE_ROW_COUNT_MISMATCH",
                "응답에 지정한 구 또는 계약월과 일치하지 않는 거래가 있습니다.": "PARTITION_MISMATCH",
                "수집 중 원본의 페이지 정보가 바뀌었습니다.": "PAGE_TOTAL_CHANGED",
            }.get(message, "UNCLASSIFIED")
    elif kind == "PageSizeError":
        reason = "PAGE_SIZE_ERROR"
    elif kind == "ValueError" and message == "RTMS_PARTITION_MISMATCH":
        reason = "PARTITION_MISMATCH"
    result = {"error_type": kind, "reason": reason, "stage": context.get("stage", "SETUP")}
    for key in ("month", "district"):
        if context.get(key) is not None:
            result[key] = context[key]
    if code is not None:
        result["api_code"] = code
    return result


def format_failure(record):
    """Allowlist values again in the parent process before printing."""
    if not isinstance(record, dict):
        return "WORKER_DIAGNOSTIC_UNAVAILABLE"
    parts = []
    for key, allowed in (("error_type", ERROR_TYPES | {"OTHER"}), ("reason", REASONS), ("stage", STAGES)):
        value = record.get(key)
        if not isinstance(value, str) or value not in allowed:
            return "WORKER_DIAGNOSTIC_UNAVAILABLE"
        parts.append(f"{key}={value}")
    for key, pattern in (("month", r"20[0-9]{2}(0[1-9]|1[0-2])"), ("api_code", r"(?:HTTP )?[0-9]{1,3}")):
        value = record.get(key)
        if isinstance(value, str) and re.fullmatch(pattern, value):
            parts.append(f"{key}={value}")
    if record.get("district") in SEOUL:
        parts.append(f"district={record['district']}")
    return " | ".join(parts)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    context = {"stage": "SETUP"}
    out = Path(args[2])
    try:
        run(args[0], Path(args[1]), out, date.fromisoformat(args[3]), args[4:] or None, context)
        return 0
    except Exception as exc:
        # Keep a failure report separate from success output; discard raw exception text.
        try:
            write_json(out.parent / "worker_failure.json", classify_failure(exc, context))
        except OSError:
            pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
