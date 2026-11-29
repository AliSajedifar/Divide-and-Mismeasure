"""Project-centric execution with completed findings separate from failures."""
from collections import Counter
from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
import time
import math
from . import __version__, adapters, evidence, mapping, views
from .artifacts import Artifacts, strict_json
from .contracts import PROFILE, METHODS, METRICS, IDS, InputError, PreflightError, require, outcome, stable, fields, digest
from .metrics.structural import structural
from .metrics.cohesion import cohesion
from .metrics.size import ned, justified
from .metrics.reference import reference
from .reporting import write_packet, write_json
from .cover_data import apply_identity_overlay, load_business_reference

def read_request(path):
    raw = Path(path).read_bytes()
    request, _ = strict_json(raw)
    fields(request, {'schema_version': str, 'profile_id': str, 'projects': list}, 'INVALID_REQUEST_SCHEMA')
    require(request.get('schema_version') == 'mono2micro_eval_request_v1', 'INVALID_REQUEST_SCHEMA')
    require(request.get('profile_id') != 'mono2micro_static_candidate_v1.2', 'HISTORICAL_PROFILE_REQUIRES_EXPLICIT_1_3_MIGRATION')
    require(request.get('profile_id') in (PROFILE, 'mono2micro_native_cover_v1'), 'UNSUPPORTED_PROFILE')
    require(request.get('candidate_scope', 'representative') in ('representative', 'all-exported'), 'INVALID_CANDIDATE_SCOPE')
    if request['profile_id'] == 'mono2micro_native_cover_v1':
        require('metrics' not in request, 'COVER_PROFILE_USES_ALL_TEN_METRICS')
    require(type(request.get('assigned_only_diagnostics', True)) is bool, 'INVALID_ASSIGNED_ONLY_DIAGNOSTICS')
    allowed_metrics = set(METRICS)
    if request.get('study_policy_id'):
        from .dual_views import POLICY
        from .dual_engine import SOURCE_METRICS
        require(request['study_policy_id'] in (POLICY, 'mono2micro_dual_view_relative_size_v2') and request['profile_id'] == PROFILE, 'UNSUPPORTED_STUDY_POLICY')
        require(request.get('candidate_scope', 'representative') == 'representative', 'POLICY_REQUIRES_SELECTED_PARENTS')
        require(request.get('metrics', SOURCE_METRICS) == SOURCE_METRICS, 'INVALID_CAMPAIGN_METRIC_REQUEST')
        request['metrics'] = SOURCE_METRICS
        allowed_metrics.add('NED-R')
    requested = request.get('metrics', list(METRICS))
    require(isinstance(requested, list) and all(isinstance(x, str) for x in requested) and set(requested) <= allowed_metrics and requested, 'INVALID_METRIC_REQUEST')
    require(len(requested) == len(set(requested)), 'DUPLICATE_METRIC_REQUEST')
    for project in request['projects']:
        fields(project, {'subject_id': str, 'source_snapshot_id': str, 'evidence': (dict, str)}, 'INVALID_PROJECT_REQUEST')
    require('r10' not in request, 'UNSUPPORTED_R10_COHORT_IMPORT')
    fields(request, {'runs': list}, 'INVALID_REQUEST_SCHEMA')
    for run in request['runs']:
        fields(run, {'run_id': str, 'method_id': str, 'subject_id': str, 'native_format_id': str, 'artifacts': dict}, 'INVALID_RUN_REQUEST')
        require(run['method_id'] in METHODS, 'UNSUPPORTED_METHOD', f"{run['method_id']}; registered methods: {', '.join(METHODS)}")
        require(run['artifacts'].get('assignment') is not None, 'MISSING_ASSIGNMENT_REF', run['run_id'])
        if request.get('study_policy_id') == 'mono2micro_dual_view_relative_size_v2' and run['method_id'] == 'mo2om':
            fields(run, {'slot_id': str}, 'MISSING_STUDY_SLOT_ID')
        run.setdefault('binding', {'kind': 'direct_ids'})
        fields(run['binding'], {'kind': str}, 'INVALID_BINDING_REQUEST')
    profile, _ = strict_json(files('mono2micro_eval').joinpath('profiles/'+request['profile_id']+'.json').read_bytes())
    require(profile['profile_id'] == request['profile_id'], 'PROFILE_DATA_MISMATCH')
    request['_request_artifact'] = {'original_locator': str(path), 'resolved_path': str(Path(path).resolve()), 'observed_sha256': digest(raw), 'observed_bytes': len(raw)}
    return request

def record_view(packet, run, candidate, view, assigned=None):
    vid = f'{run["run_id"]}/{candidate.candidate_id}/{view["panel"]}/{view["policy"]}'
    def population(ids):
        key = stable(sorted(ids)); packet['populations'].setdefault(key, sorted(ids)); return key
    stored = {k: v for k, v in view.items() if k not in ('base','scored','membership','active')}
    if assigned is not None:
        stored['assigned_population'] = population(assigned)
    hard = view.get('hard_established', True)
    stored.update(base_population=population(view['base']), scored_population=population(view['scored']), base_count=len(view['base']), scored_count=len(view['scored']), K_active=len(view['active']) if hard else None, active_services=sorted(view['active']) if hard else None, native_descriptor_ref=f'{run["run_id"]}/{candidate.candidate_id}')
    require(vid not in packet['views'] or packet['views'][vid] == stored, 'CONFLICTING_VIEW_IDENTITY', vid)
    packet['views'][vid] = stored
    return vid

def metric_rows(run, project, candidate, ev, bound, requested, packet, diagnostics):
    produced = []
    class_view_bound = views.class_bound(bound, ev) if justified(ev.get('unit_policies', {}).get('TYPE')) else bound
    def emit(view, family, result, component=None):
        for key in ('value','raw_value'):
            if result[key] is not None and not math.isfinite(result[key]): raise ArithmeticError('Nonfinite metric result')
        if result['value'] is not None:
            low,high=(-1,1) if family=='SM' else ((-.5,1) if family=='ARI' else ((0,float('inf')) if family=='IFN' else (0,1)))
            if not low-1e-12 <= result['value'] <= high+1e-12: raise ArithmeticError('Metric result outside profile range')
        # Executable pairs cannot identify their lifted TYPE owners on readback.
        # Retain the owner identities even when split classes block hard scoring.
        assigned = view['base'] & class_view_bound['assigned'] if 'class_admission' in view else None
        vid = record_view(packet, run, candidate, view, assigned)
        comparison = views.comparability(project, ev, view, family)
        input_fingerprint = stable({'evidence_panel': comparison, 'binding_and_membership': bound.get('input_fingerprint'), 'view_membership': sorted(view['membership'].items()), 'class_admission': view.get('class_admission'), 'scored': sorted(view['scored']), 'policy': view['policy'], 'component': component, 'implementation': packet['implementation']['source_fingerprint']})
        eligible = candidate.representative and view['scope_status'] == 'FULL' and result['status'] == 'VALUE'
        flags = result.get('evidence_flags', [])
        exclusions = []
        if not eligible: exclusions.append('NOT_COMPARABLE_FULL_REPRESENTATIVE_VALUE')
        if family in ('CHD', 'CHM') and not result['support'].get('operation_pair_count', 0): exclusions.append('NO_COMPARABLE_OPERATION_PAIRS')
        if family == 'CHD' and result['support'].get('operation_pair_count', 0) and not result['support'].get('lexical_pair_count_with_nonempty_union', 0): exclusions.append('NO_LEXICAL_EVIDENCE')
        produced.append(dict(result, result_id=f'{vid}/{family}/{component or "scalar"}', run_id=run['run_id'], method_id=run['method_id'], subject_id=run['subject_id'], source_snapshot_id=run['source_snapshot_id'], condition=run.get('condition'), runtime=run.get('runtime'), candidate_id=candidate.candidate_id, input_fingerprint=input_fingerprint, count_mode=ev.get('count_modes', {}).get(view['unit']) if family in ('SM','ICP','IFN') else None,
                             family=family, metric_id=IDS[family], component=component, profile_id=PROFILE, profile_version='1.3', view_id=vid, scope_status=view['scope_status'],
                             evidence_flags=flags, main_table_eligible=eligible, summary_eligible=not exclusions, summary_exclusion_reasons=exclusions, comparability_key=comparison))
    all_views = [v for v in views.build(class_view_bound, ev, diagnostics) if v['panel'] == 'entity']
    all_views += [v for v in views.build(bound, ev, diagnostics) if v['panel'] == 'operation']
    for view in all_views:
        families = [f for f in requested if f in (('SM','ICP','IFN','NED') if view['panel']=='entity' else ('CHD','CHM'))]
        graph_results = None
        for family in families:
            block = view['blocked']
            graph_issue = ev.get('graph_issues', {}).get(view['unit'])
            if family in ('SM','ICP','IFN') and ((graph_issue and graph_issue['status'] == 'UNAVAILABLE') or (not graph_issue and view['unit'] not in ev['graphs'])):
                missing_graph = graph_issue or {'status': 'UNAVAILABLE', 'reason_code': 'CALL_GRAPH_NOT_AVAILABLE'}
                if block and block['status'] == 'INVALID':
                    result = outcome('INVALID', block['reason_code'], support={
                        'issues': [*bound['issues'], missing_graph], 'class_admission': view.get('class_admission')})
                else:
                    result=outcome('UNAVAILABLE', missing_graph['reason_code'], support={'issues': bound['issues']} if bound['issues'] else None)
            elif family == 'NED' and ev.get('unit_policy_issues', {}).get(view['unit']):
                result = outcome('INVALID', 'INVALID_UNIT_POLICY')
            elif family == 'NED' and not justified(ev.get('unit_policies', {}).get(view['unit'])) and (not block or block['reason_code']=='INCOMPLETE_HARD_ASSIGNMENT'):
                result=outcome('NATIVE_ONLY','UNJUSTIFIED_SIZE_BAND_UNIT')
            elif block: result = outcome(block['status'], block['reason_code'], support={'issues': bound['issues'], 'class_admission': view.get('class_admission')})
            elif family in ('SM','ICP','IFN'):
                if graph_issue: result = outcome(graph_issue['status'], graph_issue['reason_code'])
                elif view['unit'] not in ev['graphs']: result = outcome('UNAVAILABLE', 'CALL_GRAPH_NOT_AVAILABLE')
                else:
                    if graph_results is None:
                        edges = [(a,b,n) for a,b,n in ev['graphs'][view['unit']] if a in view['scored'] and b in view['scored']]
                        graph_results = structural(view['membership'], edges, ev['count_modes'][view['unit']])
                    result = graph_results[family]
            elif family == 'NED': result = ned(view['membership'], view['unit'], ev.get('unit_policies', {}).get(view['unit']))
            else: result = cohesion(ev['operations'], view['membership'], view['active'], family=='CHM')
            emit(view, family, result)
    reference_families = [f for f in requested if f in ('ARI', 'PairPRF')]
    if reference_families:
        ref = project.get('_reference')
        refbound = class_view_bound if ref and ref['unit'] == 'TYPE' else bound
        issue = views.issue_for(refbound['issues'])
        if issue and issue['reason_code'] == 'OVERLAPPING_MEMBERSHIP': issue = dict(issue, reason_code='NO_COMPATIBLE_HARD_VIEW')
        refbase = set(ref['population']) if ref else set()
        assigned = {e: refbound['membership'][e] for e in refbase if e in refbound['membership']}
        view = {'panel':'reference', 'policy':'fixed_reference_v1', 'unit':ref['unit'] if ref else bound['unit'], 'base':refbase, 'scored':set(assigned), 'membership':assigned, 'active':set(assigned.values()), 'scope_status':'FULL' if ref and len(assigned)==len(refbase) else ('PARTIAL' if ref else 'UNKNOWN'), 'sizes':dict(Counter(assigned.values())), 'parent_coverage':all_views[0]['parent_coverage']}
        view.update(reference_policy=ref.get('policy_id') if ref else None,reference_digest=stable(ref) if ref else None)
        view['assigned_count'] = len(refbase & refbound.get('assigned', set()))
        view['hard_established'] = refbound.get('hard_established', True)
        if 'class_admission' in refbound: view['class_admission'] = refbound['class_admission']
        if not view['hard_established']: view['sizes'] = None
        if project.get('_reference_issue'):
            ref_issue = project['_reference_issue']; refresult = {k: outcome(ref_issue['status'], ref_issue['reason_code']) for k in ('ARI','precision','recall','f1')}
        elif not ref: refresult = {k: outcome('UNAVAILABLE','REFERENCE_POLICY_NOT_AVAILABLE') for k in ('ARI','precision','recall','f1')}
        elif issue: refresult = {k: outcome(issue['status'], issue['reason_code']) for k in ('ARI','precision','recall','f1')}
        elif ref['unit'] != refbound['unit']: refresult = {k: outcome('NATIVE_ONLY','REFERENCE_UNIT_NOT_COMPATIBLE') for k in ('ARI','precision','recall','f1')}
        elif len(assigned) != len(refbase): refresult = {k: outcome('UNAVAILABLE','INCOMPLETE_REFERENCE_ASSIGNMENT') for k in ('ARI','precision','recall','f1')}
        else: refresult = reference(assigned, ref['labels'])
        # No candidate-specific intersection is scored for an incomplete hard task.
        if any(r['status'] in ('INVALID', 'UNAVAILABLE', 'NATIVE_ONLY') for r in refresult.values()): view['scored'] = set()
        if 'ARI' in reference_families: emit(view, 'ARI', refresult['ARI'])
        if 'PairPRF' in reference_families:
            for component in ('precision','recall','f1'): emit(view, 'PairPRF', refresult[component], component)
    return produced

def replay_record(run, project, candidate, ev, bound, store, rows):
    assignment = run['artifacts']['assignment']; raw = store.read(assignment)
    refs=[project['evidence'],assignment]+[run['artifacts'][key] for key in ('axis','axis_check') if key in run['artifacts']]
    provenance=run['binding'].get('provenance',{})
    if provenance.get('scaffold'): refs.append({'path':provenance['scaffold'],'member':'mappings/METHOD_NATIVE_ENTITY_MAPPING.json'})
    if provenance.get('closure'): refs.append({'path':provenance['closure'],'member':'CHANGED_MAPPING_DELTA.json'})
    keys={str(store.path(ref['path']))+('!'+ref['member'] if ref.get('member') else '') for ref in refs}
    return {'schema_version':'bounded_real_replay_v1','profile_id':PROFILE,'source_snapshot_id':project['source_snapshot_id'],'run_id':run['run_id'],'method_id':run['method_id'],'candidate_id':candidate.candidate_id,
            'native_execution_identity':run.get('native_execution_identity'),'input_run_id':run.get('input_run_id'),'condition':run.get('condition'),'count_mode':ev['count_modes'].get(bound['unit']),'unit_policy':ev['unit_policies'].get(bound['unit']),'evidence_fingerprints':ev['fingerprints'],'binding_and_membership_fingerprint':bound['input_fingerprint'],'operation_scope':'source_named_declared_v1',
            'source_artifact':project['evidence'],'assignment_artifact':assignment,'assignment_original_text':raw.decode('utf-8-sig'),'assignment_encoding':'utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8','assignment_observed_sha256':__import__('hashlib').sha256(raw).hexdigest(),
            'binding_provenance':run['binding'].get('provenance',run['binding']),'consumed_artifact_provenance':[value for key,value in store.observed.items() if key in keys],'native_alias_canonical_pairs':bound['binding_pairs'],'base_TYPE_ids':sorted(bound['base']),'scored_TYPE_ids':sorted(bound['membership']), 'hard_memberships':dict(sorted(bound['membership'].items())), 'active_services':sorted(set(bound['membership'].values())),
            'graph_available':'TYPE' in ev['graphs'],'positive_entity_pair_counts':[(a,b,n) for a,b,n in ev['graphs'].get('TYPE',[]) if a!=b and a in bound['membership'] and b in bound['membership']],
            'diagonal_evidence_known':'TYPE' in ev['graphs'],'observed_diagonal_pairs':[(a,b,n) for a,b,n in ev['graphs'].get('TYPE',[]) if a==b],
            'eligible_operations':[ev['operations'][k] for k in sorted(ev['operations'])], 'result_ids':[x['result_id'] for x in rows], 'actual_slice_results':rows,
            'limits':'Captured from the evaluator path; supports arithmetic and bounded binding review, not independent upstream extraction validation.'}

def implementation_identity(profile_id=PROFILE):
    root = Path(__file__).resolve().parent
    paths = sorted(list(root.rglob('*.py')) + list((root/'profiles').glob('*.json')))
    inventory = [{'path': str(p.relative_to(root)).replace('\\', '/'), 'sha256': digest(p.read_bytes())} for p in paths]
    identity = {'version': __version__, 'source_fingerprint': stable(inventory), 'source_inventory': inventory, 'profile_id': profile_id, 'profile_sha256': digest((root/'profiles'/f'{profile_id}.json').read_bytes()), 'operation_scope': 'source_named_declared_v1', 'tokenizer': 'monoembed_simple_name_case_preserving_v1', 'active_service_policy': 'INCLUDED_ENTITY_SUPPORTED'}
    if profile_id == 'mono2micro_native_cover_v1':
        identity.update(active_service_policy='PANEL_SPECIFIC', active_service_policies={
            'operation': 'OPERATION_BEARING_SERVICES', 'type': 'TYPE_PRESENCE_SUPPORTED',
            'reference': 'FIXED_REFERENCE_TYPE_PRESENCE; KNOWN_EMPTY_ADDS_NO_SERVICE'},
            reused_historical_kernel_lineage={'profile_id': 'mono2micro_static_candidate_v1.2', 'profile_sha256': digest((root/'profiles'/'mono2micro_static_candidate_v1.2.json').read_bytes()), 'scope': 'Tokenizer and signature/Jaccard helpers; not the active measurement profile'})
    return identity

def load_business_hard_reference(project, ev, reference_data):
    """Lossless connection of the frozen business-only reference to a hard task."""
    try:
        subject = project['subject_id']
        require(reference_data['all_ids'].get(subject, set()) == ev['units'].get('TYPE'), 'REFERENCE_SNAPSHOT_ID_SET_MISMATCH', subject)
        raw = ev.get('_source_bundle')
        require(raw is not None, 'REFERENCE_SOURCE_FILE_BINDING_NOT_AVAILABLE', status='UNAVAILABLE')
        entities = {r['id']: r for r in raw['entities']}; sources = {r['id']: r for r in raw['source_files']}
        for row in reference_data['source_rows']:
            if row['subject'] != subject: continue
            source = sources[entities[row['canonical_entity_id']]['file_id']]
            require(source['path'] == row['source_path'] and source['original_hash'] == row['source_sha256'], 'REFERENCE_SOURCE_FILE_MISMATCH', row['canonical_entity_id'])
        records = [r for r in reference_data['records'] if r['subject'] == subject]
        project['_reference'] = {'schema_version': 'mono2micro_fixed_reference_v1', 'policy_id': reference_data['policy_id'],
            'unit': 'TYPE', 'source_snapshot_id': project['source_snapshot_id'],
            'population': sorted(r['canonical_entity_id'] for r in records),
            'labels': {r['canonical_entity_id']: tuple(r['reference_label']) for r in records},
            'records': records, 'interpretation': reference_data['interpretation'],
            'provenance': {k: reference_data[k] for k in ('source_csv_sha256', 'projection_sha256', 'definitions_sha256')},
            'schema_adaptation': 'Original three-part label preserved as an immutable tuple; no relabeling or population change.'}
    except InputError as exc: project['_reference_issue'] = exc.record()

def load_reference(project, store, ev):
    if not project.get('reference'): return
    try:
        ref = store.json(project['reference'])
        fields(ref, {'schema_version': str, 'policy_id': str, 'source_snapshot_id': str, 'population': list, 'labels': dict, 'unit': str}, 'INVALID_FIXED_REFERENCE_POLICY')
        require(ref['schema_version'] == 'mono2micro_fixed_reference_v1' and ref['policy_id'], 'INVALID_FIXED_REFERENCE_POLICY')
        require(all(isinstance(x, str) for x in ref['population']), 'INVALID_REFERENCE_IDENTITY')
        require(ref['source_snapshot_id'] == project['source_snapshot_id'] and set(ref['labels']) == set(ref['population']) and len(set(ref['population'])) == len(ref['population']), 'INVALID_REFERENCE_IDENTITY')
        require(all(isinstance(v, str) or type(v) is int for v in ref['labels'].values()), 'INVALID_REFERENCE_LABEL')
        require(ref['unit'] in ev['units'] and set(ref['population']) <= ev['units'][ref['unit']], 'REFERENCE_POPULATION_OUTSIDE_BASE')
        project['_reference'] = ref
    except InputError as exc: project['_reference_issue'] = exc.record()

def prepare_evaluation(manifest_path, out, candidate_scope, run_filter, replay):
    """Reject requests and conflicting destinations before creating any output."""
    try:
        out = Path(out).resolve()
        require(not out.exists(), 'OUTPUT_ALREADY_EXISTS', str(out))
        if replay:
            target = Path(replay).resolve()
            require(not target.exists(), 'OUTPUT_ALREADY_EXISTS', str(target))
            require(target != out and out not in target.parents and target not in out.parents, 'CONFLICTING_OUTPUT_DESTINATIONS')
        request = read_request(manifest_path)
        if candidate_scope:
            require(candidate_scope in ('representative', 'all-exported'), 'INVALID_CANDIDATE_SCOPE')
            request['candidate_scope'] = candidate_scope
        if request.get('study_policy_id'):
            require(request.get('candidate_scope', 'representative') == 'representative', 'POLICY_REQUIRES_SELECTED_PARENTS')
        store = Artifacts(manifest_path.parent, request.get('root_mappings'))
        runs = request['runs']; projects = {p['subject_id']: p for p in request['projects']}
        require(len(projects) == len(request['projects']) and len({r['run_id'] for r in runs}) == len(runs), 'DUPLICATE_REQUEST_ID')
        if run_filter:
            require(any(r['run_id'] == run_filter for r in runs), 'RUN_NOT_FOUND', run_filter)
            runs = [r for r in runs if r['run_id'] == run_filter]
        require(all(r['subject_id'] in projects for r in runs), 'PROJECT_NOT_FOUND')
        return request, store, runs, projects, out
    except InputError as exc: raise PreflightError(exc.reason, exc.detail, exc.status) from exc
    except (OSError, UnicodeError) as exc: raise PreflightError('REQUEST_INPUT_NOT_READABLE', str(exc)) from exc

def evaluate(manifest_path, out, candidate_scope=None, run_filter=None, replay=None):
    manifest_path=Path(manifest_path).resolve()
    try: selected_profile=read_request(manifest_path)['profile_id']
    except InputError as exc: raise PreflightError(exc.reason,exc.detail,exc.status) from exc
    except (OSError,UnicodeError) as exc: raise PreflightError('REQUEST_INPUT_NOT_READABLE',str(exc)) from exc
    if selected_profile == 'mono2micro_native_cover_v1':
        from .cover_engine import evaluate_cover
        return evaluate_cover(manifest_path,out,candidate_scope,run_filter,replay)
    start=time.perf_counter()
    request, store, runs, projects, out = prepare_evaluation(manifest_path, out, candidate_scope, run_filter, replay)
    business_reference = None; business_reference_issue = None
    if request.get('fixed_business_reference') and any(f in request.get('metrics', METRICS) for f in ('ARI', 'PairPRF')):
        try: business_reference = load_business_reference(request['fixed_business_reference'], store)
        except InputError as exc: business_reference_issue = exc.record()
    packet={'schema_version':'mono2micro_eval_packet_v2','profile_id':PROFILE,'evaluator_version':__version__, 'implementation': implementation_identity(), 'invocation_id':datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'),'processing_state':'IN_PROGRESS','candidate_scope':request.get('candidate_scope','representative'), 'metric_request':request.get('metrics',list(METRICS)), 'assigned_only_diagnostics':request.get('assigned_only_diagnostics',True), 'request_manifest':str(manifest_path),'requested_run_ids':[r['run_id'] for r in runs],'import_summary':request.get('import_summary'), 'projects':[], 'runs':[], 'catalog':[], 'views':{}, 'populations':{}, 'findings':[]}
    packet.update(request_artifact=request['_request_artifact'], effective_options={'candidate_scope': packet['candidate_scope'], 'run_filter': run_filter, 'assigned_only_diagnostics': packet['assigned_only_diagnostics'], 'metrics': packet['metric_request'], 'replay_run_id': request.get('replay_run_id'), 'overrides': {'candidate_scope': candidate_scope, 'run_filter': run_filter}}, chd_name_policy='java_constructor_executable_detail_source_name_v1')
    profile, _ = strict_json(files('mono2micro_eval').joinpath('profiles/'+PROFILE+'.json').read_bytes())
    packet.update(profile_version='1.3', profile_contract=profile, profile_sha256=packet['implementation']['profile_sha256'],
                  identity_overlay=request.get('identity_overlay'), reference_input=request.get('fixed_business_reference'))
    if request.get('study_policy_id'):
        from . import dual_engine
        try: dual_engine.initialize(packet, request, store)
        except InputError as exc: raise PreflightError(exc.reason, exc.detail, exc.status) from exc
    out.mkdir(parents=True)
    write_json(out/'manifest.json',packet); results=[]
    try:
        for subject, project in projects.items():
            project_runs=[r for r in runs if r['subject_id']==subject]
            if not project_runs: continue
            print(f'Loading shared evidence: {subject}',flush=True)
            try:
                ev=evidence.load(project,store,retain_source=business_reference is not None)
            except InputError as exc:
                packet['projects'].append({'subject_id':subject,'source_snapshot_id':project['source_snapshot_id'],'summary':{'issue':exc.record()}})
                for run in project_runs:
                    packet['findings'].append(dict(exc.record(),run_id=run['run_id']))
                    packet['runs'].append({'run_id':run['run_id'],'method_id':run['method_id'],'subject_id':subject,'processing_state':'COMPLETED_WITH_INPUT_FINDING','candidate_count':None,'result_count':0,'issue':exc.record()})
                continue
            if any(f in packet['metric_request'] for f in ('ARI', 'PairPRF')):
                if business_reference: load_business_hard_reference(project, ev, business_reference)
                elif business_reference_issue: project['_reference_issue'] = business_reference_issue
                else: load_reference(project, store, ev)
            ev.pop('_source_bundle', None)
            if request.get('study_policy_id'): dual_engine.prepare_project(project, ev, packet)
            packet['projects'].append({'subject_id':subject,'source_snapshot_id':project['source_snapshot_id'],'evidence':project['evidence'],'summary':ev['summary'], 'reference':project.get('_reference'), 'reference_issue':project.get('_reference_issue')})
            for run in project_runs:
                print(f'Evaluating saved output: {run["run_id"]}',flush=True)
                run.setdefault('source_snapshot_id', project['source_snapshot_id'])
                run_summary={k:run.get(k) for k in ('run_id','method_id','subject_id','source_snapshot_id','runtime','condition','condition_id','outcome','run_outcome','seed','repetition','native_execution_identity','method_implementation','input_run_id','effective_overlay_id')}
                run_summary.update(artifacts=run['artifacts'],binding_route=run['binding']['kind'],binding_provenance=run['binding'].get('provenance',run['binding']))
                before=len(results)
                try:
                    run, overlay_records = apply_identity_overlay(run, project, request.get('identity_overlay'), store)
                    run_summary['identity_overlay_records'] = overlay_records
                    require(run['source_snapshot_id'] == project['source_snapshot_id'], 'RUN_SOURCE_SNAPSHOT_MISMATCH')
                    candidates=adapters.read(run,store)
                    require(all(isinstance(c.candidate_id, str) and c.candidate_id for c in candidates) and len({c.candidate_id for c in candidates}) == len(candidates), 'DUPLICATE_OR_INVALID_CANDIDATE_ID')
                    if run.get('_native_auxiliary'): run_summary['native_auxiliary']=run['_native_auxiliary']
                    if run.get('_auxiliary_findings'):
                        run_summary['auxiliary_findings'] = run['_auxiliary_findings']
                        packet['findings'].extend(dict(x, run_id=run['run_id']) for x in run['_auxiliary_findings'])
                    run_summary.update(candidate_count=len(candidates),representative_ids=[c.candidate_id for c in candidates if c.representative])
                    if not run_summary['representative_ids']: run_summary['representative_issue']='TERMINAL_REPRESENTATIVE_NOT_ESTABLISHED'
                    for candidate in candidates:
                        requested=packet['candidate_scope']=='all-exported' or candidate.representative
                        catalog={'run_id':run['run_id'],'candidate_id':candidate.candidate_id,'unit':candidate.unit,'role':candidate.role,'representative':candidate.representative,'metadata':candidate.metadata,'scheduling_state':'REQUESTED' if requested else 'NOT_REQUESTED'}
                        native_groups={service for _,service,_ in candidate.memberships if service is not None}
                        catalog.update(native_membership_fingerprint=stable(candidate.memberships),native_membership_records=len(candidate.memberships),native_active_services=sorted(native_groups),native_unassigned_records=sum(service is None for _,service,_ in candidate.memberships))
                        packet['catalog'].append(catalog)
                        if not requested: continue
                        try: bound=mapping.bind(candidate,run,ev,store)
                        except InputError as exc:
                            bound = {'membership': {}, 'assigned': set(), 'hard_established': False, 'base': ev['units'].get(candidate.unit, set()), 'unit': candidate.unit, 'known_omitted': set(), 'unassigned': set(), 'unaccounted': set(), 'issues': list(candidate.issues) + [exc.record()], 'derivation': {}, 'duplicate_memberships': 0, 'native_descriptors': {'hard_view_established': False, 'binding_issue': exc.record()}, 'input_fingerprint': stable({'native_memberships': candidate.memberships, 'issue': exc.record()}), 'binding_pairs': []}
                        catalog.update(issues=bound['issues'],derivation=bound['derivation'],duplicate_memberships=bound['duplicate_memberships'],known_omitted_ids=sorted(bound['known_omitted']),unaccounted_ids=sorted(bound['unaccounted']),native_descriptors=bound['native_descriptors'],binding_and_membership_fingerprint=bound['input_fingerprint'])
                        packet['findings'].extend(dict(x,run_id=run['run_id'],candidate_id=candidate.candidate_id) for x in bound['issues'])
                        try:
                            if request.get('study_policy_id'):
                                rows=dual_engine.metric_rows(run,project,candidate,ev,bound,packet,store,packet['assigned_only_diagnostics'])
                            else:
                                rows=metric_rows(run,project,candidate,ev,bound,packet['metric_request'],packet,packet['assigned_only_diagnostics'])
                        except InputError as exc:
                            catalog.update(scheduling_state='COMPLETED_WITH_INPUT_FINDING', execution_issue=exc.record(), result_count=0)
                            packet['findings'].append(dict(exc.record(), run_id=run['run_id'], candidate_id=candidate.candidate_id))
                            continue
                        results.extend(rows)
                        catalog['scheduling_state']='COMPLETED';catalog['result_count']=len(rows)
                        if replay and request.get('replay_run_id')==run['run_id'] and candidate.representative:
                            target=Path(replay);target.parent.mkdir(parents=True,exist_ok=True);write_json(target,replay_record(run,project,candidate,ev,bound,store,rows))
                    run_summary['processing_state']='COMPLETED'
                except InputError as exc:
                    packet['findings'].append(dict(exc.record(),run_id=run['run_id']))
                    run_summary.update(processing_state='COMPLETED_WITH_INPUT_FINDING',issue=exc.record())
                    for item in packet['catalog']:
                        if item['run_id']==run['run_id'] and item['scheduling_state']=='REQUESTED':
                            item.update(scheduling_state='COMPLETED_WITH_INPUT_FINDING',execution_issue=exc.record(),result_count=0)
                run_summary['result_count']=len(results)-before;packet['runs'].append(run_summary)
            del ev
        packet.update(processing_state='COMPLETED',status_counts=dict(Counter(r['status'] for r in results)),finding_counts=dict(Counter(r['status'] for r in packet['findings'])),result_count=len(results),catalog_candidate_count=len(packet['catalog']),duration_seconds=time.perf_counter()-start,warnings=store.warnings,artifacts=list(store.observed.values()))
        packet['exit_code']=3 if packet['finding_counts'].get('INVALID') or packet['status_counts'].get('INVALID') else 0
        write_packet(out,packet,results)
        print(f'Completed: {len(packet["runs"])} runs, {len(packet["catalog"])} candidates, {len(results)} scalar rows; exit {packet["exit_code"]}',flush=True)
        return packet['exit_code']
    except BaseException as exc:
        packet.pop('exit_code', None)
        packet.update(processing_state='INTERRUPTED',failure_type=type(exc).__name__,failure_detail=str(exc),duration_seconds=time.perf_counter()-start,artifacts=list(store.observed.values()),not_completed_run_ids=[r['run_id'] for r in runs if r['run_id'] not in {x['run_id'] for x in packet['runs']}])
        # Rendering may itself have failed. Only publish the failure marker.
        write_json(out/'manifest.json',packet)
        raise
