"""Local native handling adapters for regional, building and rental chains (#124).

Existing handlers consume reviewed local snapshots; they are not S3/Glue adapters.
The live monthly worker remains unchanged. Inventory is offline and read-only.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from types import SimpleNamespace

from data.pipelines import plan_update_batch as planner, run_update_batch as batch
from data.pipelines.safety_snapshot_adapters import SNAPSHOT_TASKS
from data.pipelines import finance_legal_local_adapters as fl
from data.pipelines.finance_legal_candidate_references import REFERENCE_TASKS
from data.pipelines.regional_assembly_adapters import ASSEMBLY_TASKS

CHAIN = ('rent_parcel_link', 'regional_rent', 'admin_dong_rent_stats')
DIRECT = ('base_rate_history', 'public_rental_notices')
NATIVE = {
    'brokerage_fee_rules': ('data.handling.finance.handle_brokerage_fee', 'brokerage_fee_rules'),
    'rental_law_snapshot': ('data.handling.legal.handle_laws', 'rental_law_snapshot'),
    'admin_region_master': ('data.handling.region.run_region_master', 'region_master'),
    'admin_region_boundary': ('data.handling.region.run_sgis_admin_mapping', 'region_master'),
    'navigation_building_link': ('data.handling.housing.run_navigation_building_link', 'navigation_building_link'),
    'building_composition_age': ('data.handling.housing.run_building_composition_age', 'building_composition_age'),
    'amenity_dong_feature_quality': ('data.integration.amenity_quality.finalize_amenity_handling', 'amenity_dong_feature_quality'),
    'transit_facility_features': ('data.integration.transit_quality.gtfs.build_transit_service_bundle.build_facility', 'transit_facility_features'),
    'rent_parcel_link': ('data.handling.price.run_rent_parcel_link', 'rent_parcel_link'),
    'regional_rent': ('data.handling.price.run_seoul_rent_benchmarks', 'regional_rent'),
    'admin_dong_rent_stats': ('data.handling.price.run_seoul_admin_dong_rent_stats', 'admin_dong_rent'),
}
# Inventory is deliberately not an executable module-name registry.
# Both assembly nodes share one explicit local invocation, never two jobs.
# Only explicit local parameters; never accept a module name or shell command from JSON.
PARAMS = {
          'brokerage_fee_rules': {'laws', 'tables'},
          'rental_law_snapshot': {'source_folder'},
          'admin_region_master': {'admin', 'legal', 'navigation'},
          'admin_region_boundary': {'sgis', 'admin_master', 'official_mapping', 'official_source', 'admin_boundaries'},
          'navigation_building_link': {'navigation', 'basic', 'title', 'region_master_run'},
          'building_composition_age': {'navigation_run', 'region_run', 'sgis_run'},
          'amenity_dong_feature_quality': {'previous', 'classified_run'},
          'transit_facility_features': {'bus_run', 'subway_run', 'boundary'},
          'rent_parcel_link': {'rent', 'annex_run', 'building_run', 'region_run', 'sgis_run', 'spatial_run'},
          'regional_rent': {'rent_run', 'region_run'},
          'admin_dong_rent_stats': {'price_run', 'rent_run', 'region_run', 'sgis_run', 'building_run', 'road_csv'}}
# Exact local path contract, not a cloud-source binding or permission grant.
PATHS = {
    'brokerage_fee_rules': {'laws': ('storage/raw/legal', 'brokerage_laws.json'), 'tables': ('storage/raw/legal', 'brokerage_tables.json')},
    'rental_law_snapshot': {'source_folder': ('storage/raw/legal/rental_laws/runs', None)},
    'admin_region_master': {
        'admin': ('storage/interim/region', 'mois_seoul_admin_dong_cleaned.parquet'),
        'legal': ('storage/interim/region', 'molit_seoul_legal_dong_cleaned.parquet'),
        'navigation': ('storage/interim/housing', 'juso_seoul_navigation_building_cleaned.parquet'),
    },
    'admin_region_boundary': {
        'sgis': ('storage/interim/region', 'sgis_seoul_admin_boundary_cleaned.parquet'),
        'admin_master': ('storage/processed/.staging/region_master/runs', 'admin_region_master.parquet'),
        'official_mapping': ('storage', '.csv'),
        'official_source': ('storage/raw', '*'),
        'admin_boundaries': ('storage/interim/region', '.parquet'),
    },
    'navigation_building_link': {k: ('storage/interim/housing', None) for k in ('navigation', 'basic', 'title')},
    'amenity_dong_feature_quality': {k: ('storage', None) for k in ('previous', 'classified_run')},
    'transit_facility_features': {'bus_run': ('storage', None), 'subway_run': ('storage', None),
                                  'boundary': ('storage/processed/.staging/region_master/runs', 'admin_region_boundary.parquet')},
}
OUTPUTS = {
    'admin_region_master': {'admin_region_master.parquet', 'legal_region_master.parquet', 'legal_admin_mapping.parquet'},
    'admin_region_boundary': {'sgis_admin_mapping.parquet', 'admin_region_boundary.parquet'},
    'navigation_building_link': {'building_registry.parquet', 'navigation_buildings.parquet', 'navigation_building_parcel_mapping.parquet', 'registry_navigation_mapping.parquet'},
}
SCOPE = 'LOCAL_NATIVE_HANDLING_BINDING_NOT_CLOUD_OR_SERVICE_APPROVAL'
SPECIAL = {'building_composition_age', 'amenity_dong_feature_quality', 'transit_facility_features'} | set(fl.TASKS)
AMENITY_FILES = {'step4_report': ('previous', 'amenity_step4_validation_report.json'),
                 'wide': ('previous', 'amenity_admin_dong_features.parquet'),
                 'long': ('previous', 'amenity_admin_dong_features_long.parquet'),
                 'step3_report': ('classified_run', 'amenity_step3_validation_report.json'),
                 'classified': ('classified_run', 'amenity_service_classified_master.parquet')}
TRANSIT_FILES = {
    'bus': ('bus_stop_master_final.parquet', 'bus_route_master_final.parquet', 'bus_route_stop_final.parquet',
            'bus_stop_identifier_crosswalk.parquet', 'bus_stop_supplemental_candidates.parquet', 'bus_admin_dong_count_summary.csv'),
    'subway': ('subway_station_master_final.parquet', 'subway_physical_station_master.parquet', 'subway_station_alias.parquet'),
}
AMENITY_OUTPUTS = {'amenity_dong_features.parquet', 'amenity_dong_feature_quality.parquet',
                   'amenity_final_schema.csv', 'amenity_dong_features.csv', 'amenity_feature_policy.json'}


def exact_local_file(root, path):
    from data.common.promotion import safe
    relative = path.relative_to(root).as_posix()
    require(not any(x in relative.casefold() for x in planner.EXCLUDED), 'EXCLUDED_NATIVE_EVIDENCE')
    path = safe(root, relative)
    require(path.is_file() and not path.is_symlink(), 'NATIVE_INPUT_FILE_REQUIRED')
    return path


def amenity_evidence(root, args):
    from data.common.manifest import file_entry, read_json
    entries = {k: file_entry(exact_local_file(root, getattr(args, folder) / name), root)
               for k, (folder, name) in AMENITY_FILES.items()}
    r4 = read_json(root / entries['step4_report']['path'])
    r3 = read_json(root / entries['step3_report']['path'])
    require(r4['status'] == 'AMENITY_STEP4_FEATURES_VALIDATED' and r3['status'] == 'AMENITY_STEP3_CLASSIFICATION_VALIDATED', 'AMENITY_UPSTREAM_STATUS')
    for k in ('wide', 'long'):
        require(entries[k]['sha256'] == r4['output_sha256'][Path(entries[k]['path']).name], 'AMENITY_INPUT_HASH_MISMATCH')
    require(entries['step3_report']['sha256'] == r4['input_sha256']['prior_report']
            and entries['classified']['sha256'] == r4['input_sha256']['classified'] == r3['output_sha256'][Path(entries['classified']['path']).name], 'AMENITY_REPORT_CHAIN_MISMATCH')
    return entries


def transit_evidence(root, args):
    # Import only the existing inventory validator and facility counting functions. Never call the GTFS bundle entrypoint.
    from data.integration.transit_quality.gtfs import build_transit_service_bundle as handler
    from data.common.manifest import file_entry, read_json
    entries, reports = {}, {}
    for kind, names in TRANSIT_FILES.items():
        folder = getattr(args, kind + '_run')
        name, expected, status = handler.REPORTS[kind]
        entry = file_entry(exact_local_file(root, folder / name), root)
        require(entry['sha256'] == expected, 'TRANSIT_UNREVIEWED_INVENTORY_EDITION')
        report = read_json(root / entry['path'])
        require(report['status'] == status, 'TRANSIT_UPSTREAM_STATUS')
        entries[kind + '_report'] = entry
        reports[kind] = report
        for filename in names:
            e = file_entry(exact_local_file(root, folder / filename), root)
            require(e['sha256'] == report['output_sha256'][filename], 'TRANSIT_INPUT_HASH_MISMATCH')
            entries[filename] = e
    entries['boundary'] = file_entry(exact_local_file(root, args.boundary), root)
    require(entries['boundary']['sha256'] == reports['bus']['input_sha256']['boundary'], 'TRANSIT_BOUNDARY_HASH_MISMATCH')
    return entries, reports


def special_folder(root, task, run):
    from data.common.promotion import safe
    require(task in SPECIAL and re.fullmatch(r'[a-zA-Z0-9_-]{1,150}', run), 'NATIVE_RUN_ID_INVALID')
    relative = (f'validation/building_composition_age/preview/runs/{run}' if task == 'building_composition_age'
                else f'storage/.runs/native_update_artifacts/{task}/{run}')
    return safe(root, relative)


def execute_transit(root, args, out):
    import pandas as pd
    import tempfile
    from data.common.manifest import file_entry, write_json_atomic
    from data.common.promotion import verify
    from data.integration.transit_quality.gtfs import build_transit_service_bundle as handler
    entries, reports = transit_evidence(root, args)
    def load(name):
        p = root / entries[name]['path']
        return pd.read_csv(p, dtype={'admin_dong_id': str}, encoding='utf-8-sig') if name.endswith('.csv') else pd.read_parquet(p)
    bm, rm, rr, nodes, supplemental, old = [load(n) for n in TRANSIT_FILES['bus']]
    sm, physical, aliases = [load(n) for n in TRANSIT_FILES['subway']]
    boundary = pd.read_parquet(root / entries['boundary']['path'], columns=['admin_dong_id'])
    handler.validate_inventory(bm, rm, rr, nodes, supplemental, sm, physical, aliases, boundary, old, reports['bus'], reports['subway'])
    _, dong = handler.build_facility(bm, physical, boundary)
    require(len(dong) == 427 and dong.admin_dong_id.is_unique and set(dong.admin_dong_id) == set(boundary.admin_dong_id), 'TRANSIT_DONG_DOMAIN_MISMATCH')
    verify(root, list(entries.values()))
    require(not out.exists(), 'NATIVE_OUTPUT_EXISTS')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix='.transit-facility-') as tmp:
        stage = Path(tmp) / 'result'; stage.mkdir()
        target = stage / 'transit_admin_dong_features.parquet'
        dong.to_parquet(target, index=False)
        pd.testing.assert_frame_equal(dong, pd.read_parquet(target))
        # Bind to final location, not the temporary path.
        ref = file_entry(target, root); ref['path'] = (out / target.name).relative_to(root).as_posix()
        verify(root, list(entries.values()))
        write_json_atomic(stage / 'report.json', {'status': 'FACILITY_ONLY_LOCAL_VALIDATED', 'service_eligible': False,
                          'inputs': sorted(entries.values(), key=lambda e: e['path']), 'outputs': [ref],
                          'gtfs_read': False, 'db_writes': 0, 'rows': len(dong)})
        stage.rename(out)
    return {'status': 'FACILITY_ONLY_LOCAL_VALIDATED'}



def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def inventory(config, baseline, current, checkpoints):
    _, order = planner.graph(config)
    require(set(order) == set(DIRECT) | set(NATIVE) | set(SNAPSHOT_TASKS) | set(REFERENCE_TASKS) | set(ASSEMBLY_TASKS), 'ADAPTER_INVENTORY_GRAPH_CHANGED')
    plan = batch.build(config, baseline, current, checkpoints)
    affected = set(plan['affected_tasks'])
    rows = {}
    for task in order:
        if task in DIRECT:
            mode, status = 'DIRECT_PILOT', plan['tasks'][task]['status']
            reason = plan['tasks'][task].get('reason')
        elif task in NATIVE:
            mode, status = 'NATIVE_LOCAL', 'REVIEWED_LOCAL_BINDING_REQUIRED' if task in affected else 'NOT_SELECTED_NO_OBSERVED_CHANGE'
            reason = 'LOCAL_PREPROCESSED_INPUT_AND_NATIVE_RUNS_REQUIRED'
        elif task in SNAPSHOT_TASKS:
            mode = 'LOCAL_SNAPSHOT'
            status = 'BLOCKED_FRESH_RECOMPUTE_REQUIRED' if task in affected else 'NOT_SELECTED_SNAPSHOT_REFERENCE_ONLY'
            reason = 'EXISTING_LOCAL_REFERENCE_ONLY_NO_FRESH_SOURCE_BINDING'
        elif task in REFERENCE_TASKS:
            mode = 'S3_CANDIDATE_REFERENCE'
            status = 'BLOCKED_FRESH_RECOMPUTE_REQUIRED' if task in affected else 'NOT_SELECTED_PINNED_CANDIDATE_ONLY'
            reason = 'FIXED_LEGAL_EDITION_OR_DOCUMENT_PERMISSION_AND_DEPENDENCY_REVIEW_REQUIRED'
        else:
            mode = 'LOCAL_ASSEMBLY'
            status = 'BLOCKED_FRESH_DEPENDENCY_BINDING_REQUIRED' if task in affected else 'NOT_SELECTED_NO_OBSERVED_CHANGE'
            reason = 'SHARED_LOCAL_ASSEMBLER_REQUIRES_EXPLICIT_REVIEWED_SNAPSHOTS'
        rows[task] = {'mode': mode, 'status': status, 'reason': reason, 'affected': task in affected}
    return {'scope': 'ADAPTER_INVENTORY_NOT_EXECUTION', 'plan_sha256': planner.digest(plan), 'tasks': rows,
            'direct_pilot_adapters': len(DIRECT), 'native_local_adapters': len(NATIVE),
            'local_snapshot_adapters': len(SNAPSHOT_TASKS), 's3_candidate_references': len(REFERENCE_TASKS), 'local_assembly_adapters': len(ASSEMBLY_TASKS), 'not_connected': 0,
            'fresh_handler_unconnected': len(SNAPSHOT_TASKS) + len(REFERENCE_TASKS) + len(ASSEMBLY_TASKS), 'glue_invocations': 0, 's3_written': False,
            'rds_written': False, 'service_eligible': False}


def normalize(root, task, params):
    require(task in NATIVE and isinstance(params, dict) and set(params) == PARAMS[task], 'NATIVE_PARAMETER_SET_MISMATCH')
    values = {}
    for key, value in params.items():
        if key in ('sgis_run', 'spatial_run') and task == 'rent_parcel_link' and value is None:
            values[key] = None
            continue
        require(isinstance(value, str) and bool(value.strip()), 'NATIVE_PARAMETER_REQUIRED')
        if key in PATHS.get(task, {}):
            from data.common.promotion import safe
            require(not any(x in value.casefold() for x in planner.EXCLUDED), 'EXCLUDED_INPUT_PATH')
            base, name = PATHS[task][key]
            path = safe(root, value)
            require(path.is_relative_to(root / base) and path != root / base, 'NATIVE_INPUT_PATH_INVALID')
            if name is None:
                require(path.is_dir(), 'NATIVE_INPUT_PATH_INVALID')
            else:
                require(path.is_file() and (name == '*' or (path.suffix.lower() == name if name.startswith('.') else path.name == name)), 'NATIVE_INPUT_PATH_INVALID')
            values[key] = path
        elif key in ('rent', 'road_csv'):
            from data.common.promotion import safe
            require(not any(x in value.casefold() for x in planner.EXCLUDED), 'EXCLUDED_INPUT_PATH')
            path = safe(root, value)
            expected = root / ('storage/interim/price' if key == 'rent' else 'storage/raw')
            require(path.is_relative_to(expected) and (path.is_dir() if key == 'rent' else path.is_file() and path.suffix.lower() == '.csv'), 'NATIVE_INPUT_PATH_INVALID')
            values[key] = path if key == 'rent' else str(path)
        else:
            require(re.fullmatch(r'[a-zA-Z0-9_-]{1,150}', value), 'NATIVE_RUN_ID_INVALID')
            values[key] = value
    if task == 'rent_parcel_link':
        require(bool(values['sgis_run']) == bool(values['spatial_run']), 'SPATIAL_AND_SGIS_RUN_PAIR_REQUIRED')
    return values


def native_inputs(root, task, args):
    """Read exact evidence using the existing native handler input contracts."""
    from data.common.manifest import file_entry
    if task in fl.TASKS:
        entries = fl.inputs(root, task, args)
    elif task == 'admin_region_master':
        from data.handling.region import run_region_master as handler
        sidecars = [p.with_name(name) for p in (args.admin, args.legal)
                    for name in ('manifest.json', 'schema.json', 'validation_report.json')]
        # All three files are required here; the native handler may otherwise emit a partial master.
        official = [root / 'storage/raw' / f'{name}.{handler.EDITION}' for name in ('KIKmix', 'KIKcd_H', 'KIKcd_B')]
        for p in (args.admin, args.legal):
            handler.read_master_input(p, [p.with_name(n) for n in ('manifest.json', 'schema.json', 'validation_report.json')])
        entries = [file_entry(p, root) for p in (args.navigation, args.admin, args.legal, *sidecars, *official)]
    elif task == 'admin_region_boundary':
        import json
        import pyarrow.parquet as pq
        from data.common.promotion import safe, verify
        from data.handling.region import run_sgis_admin_mapping as handler
        sgis, _, sc = handler.sgis_input(root, args.sgis)
        admin, _, ac = handler.admin_input(root, args.admin_master)
        require(args.official_mapping != args.official_source, 'DISTINCT_OFFICIAL_EVIDENCE_REQUIRED')
        metadata = pq.read_schema(args.admin_boundaries).metadata or {}
        provenance = json.loads(metadata.get(b'dh064_boundary_provenance', b'{}'))
        require(isinstance(provenance.get('source_zip'), dict), 'BOUNDARY_PROVENANCE_REQUIRED')
        source = provenance['source_zip']
        require(source['path'].startswith('storage/raw/'), 'BOUNDARY_SOURCE_SCOPE_INVALID')
        verify(root, [source])
        evidence = [sgis, *sc, admin, *ac, args.official_mapping, args.official_source,
                    safe(root, source['path']), args.admin_boundaries]
        entries = [file_entry(p, root) for p in evidence]
    elif task == 'navigation_building_link':
        from data.handling.housing import run_navigation_building_link as handler
        _, _, evidence = handler.input_tables(root, vars(args))
        _, masters = handler.master_input(root, args.region_master_run)
        entries = [file_entry(p, root) for p in sorted(evidence | masters)]
    elif task == 'building_composition_age':
        from data.handling.housing import run_building_composition_age as handler
        _, _, entries = handler.preflight(root, args)
        entries = [*entries, file_entry(root / 'configs/building_composition_age.json', root)]
    elif task == 'amenity_dong_feature_quality':
        entries = list(amenity_evidence(root, args).values())
    elif task == 'transit_facility_features':
        entries = list(transit_evidence(root, args)[0].values())
    elif task == 'rent_parcel_link':
        from data.handling.price import run_rent_parcel_link as parcel
        _, entries = parcel.load_inputs(args, root)
    elif task == 'regional_rent':
        from data.handling.price import run_rent_parcel_link as parcel
        _, rent, _, _ = parcel.reviewed_run(root, 'rent_parcel_link', args.rent_run, ('rental_transactions.parquet',))
        _, region, _, _ = parcel.reviewed_run(root, 'region_master', args.region_run, ('admin_region_master.parquet',))
        entries = [file_entry(p, root) for p in sorted(set(rent + region))]
    elif task == 'admin_dong_rent_stats':
        from data.handling.price import run_seoul_admin_dong_rent_stats as stats
        _, entries = stats.load_inputs(root, args)
    else:
        raise ValueError('NATIVE_ADAPTER_REQUIRED')
    require(bool(entries) and len({e['path'] for e in entries}) == len(entries), 'NATIVE_EVIDENCE_INVALID')
    require(not any(any(term in e['path'].casefold() for term in planner.EXCLUDED) for e in entries), 'EXCLUDED_NATIVE_EVIDENCE')
    return sorted(entries, key=lambda e: e['path'])


def selection(plan, task):
    require(task in NATIVE, 'NATIVE_ADAPTER_REQUIRED')
    require(task in plan['affected_tasks'], 'NO_OBSERVED_CHANGE_FOR_TASK')
    require(plan['tasks'][task]['status'] == 'ADAPTER_REQUIRED', 'NATIVE_TASK_NOT_PENDING')


def build_binding(root, plan, task, params, *, reviewer, reference, inputs=native_inputs):
    selection(plan, task)
    require(isinstance(reviewer, str) and 0 < len(reviewer.strip()) <= 100
            and isinstance(reference, str) and 0 < len(reference.strip()) <= 500, 'LOCAL_INPUT_REVIEW_REQUIRED')
    values = normalize(root, task, params)
    entries = inputs(root, task, SimpleNamespace(**values))
    return {'version': 1, 'scope': SCOPE, 'plan_sha256': planner.digest(plan), 'task': task,
            'parameters': params, 'inputs': entries, 'reviewed_by': reviewer.strip(), 'review_ref': reference.strip(),
            'service_eligible': False, 'cloud_source_binding_verified': False}


def call_native(root, task, args, run):
    """Run the actual repository handler, not a replacement algorithm."""
    if task in fl.TASKS:
        return fl.run(root, task, args, run, special_folder(root, task, run))
    if task == 'admin_region_master':
        from data.handling.region import run_region_master as handler
        return handler.build_run(args, root, run)
    if task == 'admin_region_boundary':
        from data.handling.region import run_sgis_admin_mapping as handler
        return handler.build_run(args, run, root=root)
    if task == 'navigation_building_link':
        from data.handling.housing import run_navigation_building_link as handler
        return handler.build_run(args, root, run)
    if task == 'building_composition_age':
        from data.handling.housing import run_building_composition_age as handler
        args.run_id = run
        return handler.run_preview(root, args)
    if task == 'amenity_dong_feature_quality':
        from data.integration.amenity_quality import finalize_amenity_handling as handler
        return handler.run(args.previous, args.classified_run, special_folder(root, task, run))
    if task == 'transit_facility_features':
        return execute_transit(root, args, special_folder(root, task, run))
    if task == 'rent_parcel_link':
        from data.handling.price import run_rent_parcel_link as handler
        return handler.build_run(args, root, run)
    if task == 'regional_rent':
        from data.handling.price import run_seoul_rent_benchmarks as handler
        return handler.run(args, run, root=root)
    if task == 'admin_dong_rent_stats':
        from data.handling.price import run_seoul_admin_dong_rent_stats as handler
        return handler.run(args, run, root=root)
    raise ValueError('NATIVE_ADAPTER_REQUIRED')


def validate_output(root, task, run, expected_inputs):
    from data.common.manifest import read_json
    from data.common.promotion import verify, staging, safe
    if task in fl.TASKS:
        return fl.validate(root, task, run, special_folder(root, task, run), expected_inputs)
    if task in SPECIAL:
        return validate_special_output(root, task, run, expected_inputs)
    dataset = NATIVE[task][1]
    directory = root / 'validation' / dataset / 'handling/runs' / run
    m, r = (read_json(directory / name) for name in ('manifest.json', 'validation_report.json'))
    require(m['dataset_id'] == r['dataset_id'] == dataset and m['run_id'] == r['run_id'] == run
            and m['status'] == 'PENDING_APPROVAL', 'NATIVE_OUTPUT_MANIFEST_INVALID')
    require(sorted(m['inputs'], key=lambda e: e['path']) == expected_inputs, 'NATIVE_HANDLER_USED_DIFFERENT_INPUTS')
    require(r['status'] in {'PASS', 'WARNING'} and all(r.get(k) == 'PASS' for k in ('file_integrity', 'lineage_integrity', 'pytest_status'))
            and r['results'] and all(x['status'] == 'PASS' for x in r['results'].values()), 'NATIVE_QUALITY_FAILED')
    require(m['outputs'] and all(safe(root, e['path']).is_relative_to(root / staging(dataset, run)) for e in m['outputs']), 'NATIVE_OUTPUT_SCOPE_INVALID')
    if task in OUTPUTS:
        require({Path(e['path']).name for e in m['outputs']} == OUTPUTS[task] | {'lineage.parquet'}, 'NATIVE_OUTPUT_SET_MISMATCH')
    verify(root, m['outputs'])
    # NOT_RUN reproducibility is never treated as a completed quality gate.
    return {'status': 'NATIVE_LOCAL_VERIFIED_PENDING_REVIEW' if r.get('reproducibility') == 'PASS' else 'NATIVE_LOCAL_PREPARED_PENDING_REPRODUCIBILITY',
            'native_run_id': run, 'dataset_id': dataset, 'manifest': str((directory / 'manifest.json').relative_to(root)),
            'reproducibility': r.get('reproducibility'), 'service_eligible': False}


def validate_special_output(root, task, run, expected_inputs):
    from data.common.manifest import read_json, file_entry
    from data.common.promotion import verify
    import pyarrow.parquet as pq
    folder = special_folder(root, task, run)
    if task == 'building_composition_age':
        report_path = folder / 'preview_report.json'
        r = read_json(report_path)
        require(r['dataset_id'] == task and r['run_id'] == run and r['status'] == 'PREVIEW_COMPLETE'
                and r['policy_status'] == 'DRAFT' and r['service_eligible'] is False
                and r['input_integrity'] == r['aggregation_reconciliation'] == 'PASS', 'BUILDING_PREVIEW_NOT_VALIDATED')
        require(sorted(r['inputs'], key=lambda e: e['path']) == expected_inputs, 'NATIVE_HANDLER_USED_DIFFERENT_INPUTS')
        expected = {'building_composition_age.parquet', 'building_population_audit.parquet'}
        refs = r['outputs']
        require(r['metric_rows'] == 2562 and r['audit_rows'] > 0, 'BUILDING_PREVIEW_ROW_MISMATCH')
        counts = {'building_composition_age.parquet': r['metric_rows'], 'building_population_audit.parquet': r['audit_rows']}
        state = 'NATIVE_LOCAL_DRAFT_PREVIEW_PENDING_REVIEW'
    elif task == 'amenity_dong_feature_quality':
        report_path = folder / 'amenity_final_validation_report.json'
        r = read_json(report_path)
        require(r['status'] == 'AMENITY_FINAL_HANDLING_VALIDATED' and r['db_writes'] == 0
                and r['service_approval'] == 'DATA_HANDLING_COMPLETE_PENDING_DB_AND_ENGINE_INTEGRATION'
                and r['independent_source_aggregation_passed'] is True and r['parquet_roundtrip_passed'] is True
                and r['admin_dong_count'] == 427 and r['quality_rows'] == 7259, 'AMENITY_FINAL_NOT_VALIDATED')
        by_name = {Path(e['path']).name: e['sha256'] for e in expected_inputs}
        require(r['input_sha256'] == {k: by_name[name] for k, (_, name) in AMENITY_FILES.items()}, 'NATIVE_HANDLER_USED_DIFFERENT_INPUTS')
        expected = AMENITY_OUTPUTS
        require(set(r['output_sha256']) == expected, 'NATIVE_OUTPUT_SET_MISMATCH')
        refs = [file_entry(exact_local_file(root, folder / n), root) for n in sorted(expected)]
        require(all(e['sha256'] == r['output_sha256'][Path(e['path']).name] for e in refs), 'NATIVE_OUTPUT_HASH_MISMATCH')
        counts = {'amenity_dong_features.parquet': 427, 'amenity_dong_feature_quality.parquet': 7259}
        state = 'NATIVE_LOCAL_FINALIZATION_PENDING_REVIEW'
    else:
        report_path = folder / 'report.json'
        r = read_json(report_path)
        require(r['status'] == 'FACILITY_ONLY_LOCAL_VALIDATED' and r['service_eligible'] is False and r['gtfs_read'] is False
                and r['db_writes'] == 0 and r['rows'] == 427 and r['inputs'] == expected_inputs, 'TRANSIT_FINAL_NOT_VALIDATED')
        expected = {'transit_admin_dong_features.parquet'}; refs = r['outputs']
        counts = {'transit_admin_dong_features.parquet': 427}
        state = 'NATIVE_LOCAL_FACILITY_ONLY_PENDING_REVIEW'
    require(len(refs) == len(expected) and {e['path'] for e in refs} == {(folder / name).relative_to(root).as_posix() for name in expected}, 'NATIVE_OUTPUT_SET_MISMATCH')
    verify(root, refs)
    for name, n in counts.items():
        require(pq.ParquetFile(folder / name).metadata.num_rows == n, 'NATIVE_OUTPUT_ROW_MISMATCH')
    return {'status': state, 'native_run_id': run, 'dataset_id': task, 'report': report_path.relative_to(root).as_posix(),
            'reproducibility': 'NOT_RUN', 'service_eligible': False}


def execute_binding(root, plan, binding, run, *, previous_run=None, inputs=native_inputs,
                    caller=call_native, validator=validate_output):
    from data.common.promotion import verify, token
    token(run)
    task = binding['task']
    # Rebuild and compare the entire reviewed binding before any native writes.
    actual = build_binding(root, plan, task, binding['parameters'], reviewer=binding['reviewed_by'],
                           reference=binding['review_ref'], inputs=inputs)
    require(actual == binding, 'LOCAL_BINDING_CHANGED')
    verify(root, binding['inputs'])
    if previous_run is not None:
        require(task not in SPECIAL, 'SPECIAL_ADAPTER_REPRODUCIBILITY_REVIEW_REQUIRED')
        token(previous_run)
        require(previous_run != run, 'REPRODUCIBILITY_RUN_MUST_DIFFER')
    args = SimpleNamespace(**normalize(root, task, binding['parameters']), actor=binding['reviewed_by'],
                           previous_run=previous_run, run_tests=True, min_sample=30,
                           deposit_bin_won=5_000_000, rent_bin_won=100_000)
    returned = caller(root, task, args, run)
    status = returned.get('status') if isinstance(returned, dict) else returned
    allowed = {'COMPLETE', 'PENDING_VALIDATION', 'PENDING_APPROVAL'}
    if task in fl.TASKS:
        allowed = {fl.STATUS}
    elif task in SPECIAL:
        allowed = {'building_composition_age': {'PREVIEW_COMPLETE'}, 'amenity_dong_feature_quality': {'AMENITY_FINAL_HANDLING_VALIDATED'}, 'transit_facility_features': {'FACILITY_ONLY_LOCAL_VALIDATED'}}[task]
    if task == 'admin_region_boundary':
        # Native RELEASE_READY is a geometry contract, not service approval.
        allowed.add('RELEASE_READY')
    require(status in allowed, 'NATIVE_HANDLER_FAILED')
    verify(root, binding['inputs'])
    return validator(root, task, run, binding['inputs'])


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-root', type=Path, default=planner.DATA)
    for name in ('baseline', 'current', 'checkpoints'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--task', choices=sorted(NATIVE))
    p.add_argument('--parameters', type=Path, help='Exact local input paths and native run IDs JSON')
    p.add_argument('--reviewed-by')
    p.add_argument('--review-ref')
    p.add_argument('--binding', type=Path)
    p.add_argument('--execute-local', action='store_true')
    p.add_argument('--previous-run', help='Optional identical-input native run for reproducibility gate')
    a = p.parse_args(argv)
    root = a.data_root.resolve()
    config = read_json(root / 'configs/update_dependencies.json')
    baseline, current, checkpoints = map(read_json, (a.baseline, a.current, a.checkpoints))
    plan = batch.build(config, baseline, current, checkpoints)
    if a.execute_local:
        require(a.binding and not a.task and not a.parameters, 'EXECUTION_REQUIRES_SAVED_REVIEWED_BINDING')
        binding = read_json(a.binding)
        out = root / 'storage/.runs/native_update_adapters' / new_run_id()
        out.mkdir(parents=True, exist_ok=False)
        from data.pipelines.update_batch_lock import batch_lock
        with batch_lock(out):
            result = execute_binding(root, plan, binding, new_run_id(), previous_run=a.previous_run)
        print('NATIVE RESULT:', write_json_atomic(out / 'report.json', result))
    elif a.task:
        require(a.parameters and not a.binding and not a.previous_run, 'BINDING_PARAMETERS_REQUIRED')
        result = build_binding(root, plan, a.task, read_json(a.parameters), reviewer=a.reviewed_by, reference=a.review_ref)
        out = root / 'storage/.runs/native_update_adapters' / new_run_id() / 'binding.json'
        print('LOCAL BINDING:', write_json_atomic(out, result))
    else:
        require(not any((a.parameters, a.binding, a.previous_run, a.reviewed_by, a.review_ref)), 'UNEXPECTED_INVENTORY_ARGUMENT')
        result = inventory(config, baseline, current, checkpoints)
        for task, row in result['tasks'].items():
            print(task, '|', row['mode'], '|', row['status'])
        print('DIRECT PILOT ADAPTERS:', result['direct_pilot_adapters'])
        print('NATIVE LOCAL ADAPTERS:', result['native_local_adapters'])
        print('LOCAL SNAPSHOT ADAPTERS:', result['local_snapshot_adapters'])
        print('S3 CANDIDATE REFERENCES:', result['s3_candidate_references'])
        print('LOCAL ASSEMBLY ADAPTERS:', result['local_assembly_adapters'])
        print('NOT CONNECTED:', result['not_connected'])
        print('FRESH HANDLER UNCONNECTED:', result['fresh_handler_unconnected'])
        print('AFFECTED TASKS:', plan['affected_tasks'])
        print('NO PROCESSORS EXECUTED')
    print('GLUE INVOCATIONS: 0\nS3 WRITES: 0\nRDS WRITES: 0')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
