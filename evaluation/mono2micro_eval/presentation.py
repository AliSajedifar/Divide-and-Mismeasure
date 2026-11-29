"""Compact, offline presentation of stored packet facts, without metric arithmetic."""
from collections import defaultdict
from html import escape
import json
from statistics import median
from .contracts import METHODS

PROJECTS = {'foodfrenzy': 'FoodFrenzy', 'personal-finance': 'Personal Finance Management System', 'ticket-monster': 'Ticket Monster', 'sismics-docs': 'Sismics Docs', 'apache-roller': 'Apache Roller'}
LABELS = dict(zip(METHODS, ('MSExtractor', 'HierDec', 'Mo2oM', 'RLDec', 'MAGNET', 'Data-Centric', 'MonoEmbed')))
STATUS = {'UNDEFINED': 'Undefined', 'UNAVAILABLE': 'Unavailable', 'INVALID': 'Invalid input', 'NATIVE_ONLY': 'Native only'}

def esc(value): return escape(str(value), quote=True)
def label(value, labels): return labels.get(value, str(value).replace('-', ' ').replace('_', ' ').title())
def details(title, value):
    return '<details><summary>'+esc(title)+'</summary><pre>'+esc(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))+'</pre></details>'
def table(headers, body):
    return '<div class="table-wrap"><table><thead><tr>'+''.join('<th>'+esc(h)+'</th>' for h in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(c)+'</td>' for c in cells)+'</tr>' for cells in body)+'</tbody></table></div>'
def metric(row):
    if row is None: return 'Not requested / no result'
    value = row.get('value'); status = row['status']; reason = row.get('reason_code')
    text = f'{value:.4f}' if value is not None else STATUS.get(status, status)
    cls = 'number' if value is not None else 'status'
    return f'<span class="{cls}" title="{esc(status)}">{esc(text)}</span><small>'+esc(row.get('scope_status', 'UNKNOWN'))+(' · diagnostic / noneligible' if value is not None and not row.get('main_table_eligible') else '')+('</small><small>'+esc(reason) if reason else '')+'</small>'
def coverage(view, candidate, operation=False):
    if not view: return 'Unknown — no established view'
    descriptor = candidate.get('native_descriptors', {})
    if descriptor.get('binding_issue'): return 'Unknown — binding not established'
    key = 'scored_count' if operation else 'assigned_count'
    count = view.get(key, view.get('parent_coverage', {}).get(key))
    base = view.get('base_count')
    if count is None or base is None: return 'Unknown'
    prefix = 'At least ' if not operation and descriptor.get('resolved_count_basis') == 'LOWER_BOUND' else ''
    if operation and view.get('hard_established') is False: return 'Unknown — hard view not established'
    percentage = f' ({100*count/base:.1f}%)' if base > 0 else ''
    return esc(f'{prefix}{count} / {base}{percentage}')
def ktext(view, candidate):
    k = view.get('K_active'); requested = candidate.get('metadata', {}).get('requested_k')
    text = str(k) if k is not None else 'Unavailable (hard K)'
    if requested is not None: text += f' occupied / {requested} requested'
    if k is None: text += f'; {len(candidate.get("native_active_services", []))} known native services'
    if k == 1: text += ' · K=1'
    return esc(text)
def sizes(view):
    vector = view.get('sizes')
    if not vector: return 'Unknown' if vector is None else 'No active services'
    values = list(vector.values())
    return esc(f'{min(values)} / {median(values):g} / {max(values)}')

def render(manifest, rows):
    # Packet writing sorts object keys; match that order before and after reload.
    manifest = json.loads(json.dumps(manifest, sort_keys=True, ensure_ascii=False, allow_nan=False))
    runs = manifest.get('runs', []); catalog = manifest.get('catalog', []); views = manifest.get('views', {})
    by_run = defaultdict(list); by_candidate = defaultdict(list)
    for c in catalog: by_run[c['run_id']].append(c)
    for row in rows: by_candidate[row['run_id'], row['candidate_id']].append(row)
    subjects = list(dict.fromkeys([p['subject_id'] for p in manifest.get('projects', [])]+[r['subject_id'] for r in runs]))
    subjects.sort(key=lambda s: (list(PROJECTS).index(s) if s in PROJECTS else len(PROJECTS), s))
    methods = sorted({r['method_id'] for r in runs}, key=lambda m: (METHODS.index(m) if m in METHODS else len(METHODS), m))
    anchors = {s: f'project-{i}' for i, s in enumerate(subjects)}
    representatives = [(r, c) for r in runs for c in by_run[r['run_id']] if c.get('representative')]
    def rrows(run, c): return by_candidate[run['run_id'], c['candidate_id']]
    def rowmap(run, c, panel, policy='full'):
        return {r['component'] or r['family']: r for r in rrows(run, c) if views[r['view_id']]['panel'] == panel and views[r['view_id']]['policy'] == policy}
    def view_for(run, c, panel, policy='full'):
        return next((views[r['view_id']] for r in rrows(run, c) if views[r['view_id']]['panel'] == panel and views[r['view_id']]['policy'] == policy), {})
    def candidate_label(run, c):
        return '<b>'+esc(label(run['method_id'], LABELS))+'</b><small>'+esc(c['candidate_id'])+' · '+esc(c.get('role', 'Unknown role'))+'</small>'
    def limitations(view, c):
        notes = [view.get('scope_status', 'UNKNOWN')]
        if view.get('blocked'): notes.append(view['blocked']['reason_code'])
        if view.get('K_active') == 1: notes.append('K=1: zero ICP/IFN is not a quality verdict')
        parent = view.get('parent_coverage', {})
        if not c.get('native_descriptors', {}).get('binding_issue'):
            notes.extend(f'{k.replace("_count", "")}: {parent[k]}' for k in ('omitted_count', 'unassigned_count', 'unaccounted_count') if parent.get(k))
        if c.get('derivation', {}).get('policy_id'): notes.append('Collision invariance: occurrence pairing remains unknown; see provenance')
        return esc('; '.join(notes))
    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mono2Micro — Java Saved-Output Evaluation</title>',
        '<style>body{margin:0;background:#f5f7fa;color:#1c2939;font:15px/1.5 system-ui,sans-serif}main{max-width:1420px;margin:auto;padding:32px}h1{font-size:32px;line-height:1.2}h2{color:#235c82;margin-top:40px}h3{margin-top:26px}a{color:#205e88}nav{display:flex;gap:14px;flex-wrap:wrap}.strip,.notice{padding:14px 18px;background:#eaf1f7;border-left:3px solid #3a7197;margin:16px 0}.strip{display:flex;gap:25px;flex-wrap:wrap}.table-wrap{overflow-x:auto;margin:12px 0 20px}table{width:100%;border-collapse:collapse;font-size:13px;background:white}th,td{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid #dce3ea}th{background:#e8eef4}tr:nth-child(even){background:#f8fafc}small{display:block;font-size:11px;color:#4b5b6d;overflow-wrap:anywhere}.number{display:block;text-align:right;font-variant-numeric:tabular-nums}.status{font-weight:600}details{margin:10px 0;padding:8px;border:1px solid #dce3ea;background:white}summary{cursor:pointer;font-weight:600}pre,code{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}section{scroll-margin-top:12px}.muted{color:#4b5b6d}@media(max-width:700px){main{padding:16px}h1{font-size:26px}th,td{padding:8px;min-width:90px}}@media print{body{background:white;font-size:11px}main{max-width:none;padding:0}nav{display:none}.table-wrap{overflow:visible}table{font-size:9px}th,td{padding:5px}thead{display:table-header-group}tr,details{break-inside:avoid}h2,h3{break-after:avoid}section{break-before:auto}.notice{border:1px solid #ccc}}</style></head><body><main>',
        '<h1>Mono2Micro — Java Saved-Output Evaluation</h1><p>Corrected evaluator readback of preserved Java smoke/feasibility outputs. Final for these saved outputs; not an experiment-frozen effectiveness study.</p>',
        '<p class="muted">Evaluator '+esc(manifest.get('evaluator_version', 'Unavailable'))+' · Profile '+esc(manifest.get('profile_id', 'Unavailable'))+' · Invocation '+esc(manifest.get('invocation_id', 'Unavailable'))+' · '+esc(manifest.get('processing_state', 'Unknown'))+'</p>',
        '<div class="strip">'+''.join('<span><b>'+esc(n)+'</b> '+esc(t)+'</span>' for n,t in [(len(subjects),'projects'),(len(methods),'methods'),(sum(r.get('processing_state','').startswith('COMPLETED') for r in runs),'completed runs'),(len(manifest.get('requested_run_ids', runs)),'requested runs'),(len(catalog),'catalogue records'),(len(rows),'scalar rows')])+'</div>']
    if manifest.get('chd_name_policy') == 'java_constructor_executable_detail_source_name_v1':
        parts.append('<p class="notice">Constructor source-name mapping is corrected in this readback. Earlier 0.2.1 Java CHD values are historical and superseded for current reporting; the historical packet is preserved.</p>')
    else: parts.append('<p class="notice">Constructor correction provenance is unavailable in this packet; no correction is backfilled.</p>')
    parts.extend(['<p class="notice">Existing Mo2oM identity/overlap findings and conditional reference availability remain. Numeric absence is not zero quality. Static and lexical metrics retain the recorded Java extraction limitations.</p>',
        '<nav><a href="#index">Project / method index</a>'+''.join(f'<a href="#{anchors[s]}">{esc(label(s, PROJECTS))}</a>' for s in subjects)+'<a href="#secondary">Secondary / reference</a><a href="#candidates">All candidates</a><a href="#legend">Status legend</a><a href="#provenance">Provenance</a></nav>',
        '<h2 id="index">Project / method index</h2><p>Recorded representatives only; no ranking, substitution, or per-metric selection. Catalogue records are not independent method repetitions.</p>'])
    index = []
    for subject in subjects:
        for method in methods:
            matching = [r for r in runs if r['subject_id'] == subject and r['method_id'] == method]
            if not matching:
                index.append([f'<a href="#{anchors[subject]}">{esc(label(subject, PROJECTS))}</a>', esc(label(method, LABELS)), 'Not requested', 'Unknown', 'Unknown', 'Unknown', 'No recorded run']); continue
            for run in matching:
                selected = [c for c in by_run[run['run_id']] if c.get('representative')]
                if not selected:
                    issue = run.get('issue', {}).get('reason_code', run.get('representative_issue', 'REPRESENTATIVE_NOT_ESTABLISHED'))
                    index.append([f'<a href="#{anchors[subject]}">{esc(label(subject, PROJECTS))}</a>', esc(label(method, LABELS)), 'Not established', 'Unknown', 'Unknown', 'Unknown', esc(issue)]); continue
                for c in selected:
                    view = view_for(run, c, 'entity')
                    issues = sorted({r['reason_code'] for r in rrows(run,c) if r.get('reason_code') and r['family'] in ('SM','ICP','IFN','CHD')})
                    index.append([f'<a href="#{anchors[subject]}">{esc(label(subject, PROJECTS))}</a>', esc(label(method,LABELS)), esc(c['candidate_id']), esc(c['unit']), ktext(view,c), coverage(view,c), limitations(view,c)+'<small>'+esc('; '.join(issues))+'</small>'])
    parts.append(table(['Project','Method','Recorded representative','Entity unit','Occupied / requested K','Assignment coverage','Outcome / notes'], index))
    for subject in subjects:
        parts.append(f'<section id="{anchors[subject]}"><h2>{esc(label(subject,PROJECTS))}</h2>')
        project = next((p for p in manifest.get('projects',[]) if p['subject_id']==subject), {})
        summary = project.get('summary',{})
        parts.append('<p>Native populations: '+esc(summary.get('entity_counts','Unavailable'))+' · Eligible operations: '+esc(summary.get('eligible_operations','Unavailable'))+' · Extraction: '+esc(summary.get('achieved_mode','Unavailable'))+'.</p><p class="muted">'+esc(summary.get('graph_policy','Graph policy unavailable in project summary'))+'</p>')
        selected = sorted([(r,c) for r,c in representatives if r['subject_id']==subject], key=lambda pair: methods.index(pair[0]['method_id']))
        for run in (r for r in runs if r['subject_id']==subject and not any(c.get('representative') for c in by_run[r['run_id']])):
            parts.append('<p>'+esc(label(run['method_id'],LABELS))+': representative not established — '+esc(run.get('issue',run.get('representative_issue','Unknown')))+'. Saved candidates remain in the appendix.</p>')
        parts.append('<h3>Structural panel</h3><p>SM is signed; ICP is a fraction; IFN is provider entities per active service and may exceed one. TYPE and EXECUTABLE are distinct comparison units.</p>')
        for unit in sorted({c['unit'] for _,c in selected}):
            body=[]
            for run,c in selected:
                if c['unit']!=unit: continue
                view=view_for(run,c,'entity'); values=rowmap(run,c,'entity')
                mode=next((r.get('count_mode') for r in values.values() if r.get('count_mode')), 'Unavailable')
                body.append([candidate_label(run,c),esc(unit)+'<small>'+esc(mode)+'</small>',ktext(view,c),coverage(view,c),sizes(view),*[metric(values.get(f)) for f in ('SM','ICP','IFN')],limitations(view,c)])
            parts.append('<h4>'+esc(unit)+' graph measurements</h4>'+table(['Method / candidate','Graph unit / count mode','K active','Assigned / base','Sizes: min / median / max','SM ↑','ICP ↓','IFN ↓','Scope / limitation'],body))
        body=[]
        for run,c in selected:
            view=view_for(run,c,'operation'); values=rowmap(run,c,'operation'); support=values.get('CHD',{}).get('support',{})
            body.append([candidate_label(run,c)+'<small>OPERATION from '+esc(c['unit'])+'</small>', ktext(view,c),coverage(view,c,True),metric(values.get('CHD')),metric(values.get('CHM')),esc(support.get('operation_pair_count','Unknown'))+'<small>Nonempty lexical union pairs: '+esc(support.get('lexical_pair_count_with_nonempty_union','Unknown'))+'</small>',esc(str(support.get('services_with_zero_operations','Unknown'))+' / '+str(support.get('services_with_one_operation','Unknown'))),limitations(view,c)])
        parts.append('<h3>Operation cohesion — OPERATION population</h3>'+table(['Method / candidate / origin','K active','Scored / base operations','CHD ↑','CHM ↑ (conditional)','Operation pairs','Zero-op / one-op services','Scope / notes'],body)+'<p>All active entity-supported services remain in the macro average. Zero- and one-operation services have the declared fallback contribution of 1; these counters expose its support. An operation-bearing-only average is not substituted.</p>')
        diagnostic=[]
        for run,c in selected:
            for row in rrows(run,c):
                view=views[row['view_id']]
                if view['policy']!='assigned_only_v1': continue
                diagnostic.append([candidate_label(run,c),esc(view['unit']),coverage(view,c,view['panel']=='operation'),esc(row['family']),metric(row), 'Reduced assigned population; parent scope '+esc(view['scope_status'])])
        if diagnostic: parts.append('<h3>Assigned-only diagnostics — reduced population; not the primary full-view comparison</h3>'+table(['Method / candidate','Unit','Assigned or scored / base','Metric','Value / status','Limitation'],diagnostic))
        parts.append('</section>')
    parts.append('<h2 id="secondary">Secondary size and conditional reference panels</h2><p>NED observes the inclusive 5–20 size band where the entity unit is justified; it is not a primary quality summary. Reference policy and Go activation remain conditional. No Go results are included here.</p>')
    for subject in subjects:
        body=[]
        for run,c in representatives:
            if run['subject_id']!=subject: continue
            values=rowmap(run,c,'entity'); refs=rowmap(run,c,'reference','fixed_reference_v1')
            body.append([candidate_label(run,c),esc(c['unit']),metric(values.get('NED')),*[metric(refs.get(f)) for f in ('ARI','precision','recall','f1')]])
        parts.append('<h3>'+esc(label(subject,PROJECTS))+'</h3>'+table(['Method / candidate','Entity unit','NED (secondary)','ARI','Pairwise Precision','Pairwise Recall','Pairwise F1'],body))
    parts.append('<h2 id="candidates">All saved candidate records</h2><p>Initialization and nonrepresentative records remain visible. Full catalogue entries, memberships and result IDs are preserved in <a href="manifest.json">manifest.json</a> and <a href="results.jsonl">results.jsonl</a>.</p>')
    for run in runs:
        parts.append('<details><summary>'+esc(label(run['subject_id'],PROJECTS)+' / '+label(run['method_id'],LABELS))+f' — {len(by_run[run["run_id"]])} saved candidates</summary>')
        parts.append('<p>Run '+esc(run['run_id'])+' · Condition '+esc(run.get('condition'))+' · Native selection '+esc(run.get('representative_ids',[]))+'</p>')
        for c in by_run[run['run_id']]:
            view=view_for(run,c,'entity')
            parts.append('<details><summary>'+esc(c['candidate_id'])+' · '+esc(c.get('role'))+' · Representative: '+esc(c.get('representative'))+' · '+ktext(view,c)+'</summary>')
            parts.append('<p>'+limitations(view,c)+' · Duplicate native memberships: '+esc(c.get('duplicate_memberships','Unknown'))+'. Complete descriptors: manifest.json / catalog.</p>')
            body=[]
            for row in rrows(run,c):
                v=views[row['view_id']]
                compact={k:v for k,v in row.get('support',{}).items() if not isinstance(v,(dict,list))}
                body.append([esc(v['panel']+' / '+v['policy']+' / '+v['unit']),esc(row['family']+(' / '+row['component'] if row.get('component') else '')),metric(row),esc(compact),details('Result ID and exact support', {k:row.get(k) for k in ('result_id','value','raw_value','status','reason_code','main_table_eligible','comparability_key','support')})])
            parts.append(table(['View / policy / unit','Metric','Value / status / scope','Support summary','Canonical detail'],body))
            vectors={r['view_id']:{k:views[r['view_id']].get(k) for k in ('sizes','operation_sizes','entity_size_unit','base_count','scored_count','parent_coverage')} for r in rrows(run,c)}
            parts.append(details('Stored labeled size vectors and coverage',vectors))
            if c.get('derivation'): parts.append('<a href="#provenance">Collision receipt / provenance</a>'+details('Collision proof; occurrence matching remains unknown',c['derivation']))
            parts.append('</details>')
        parts.append('</details>')
    parts.append('<h2 id="legend">Status and interpretation</h2><p>VALUE = supported number; UNDEFINED = arithmetic/support convention has no headline value; UNAVAILABLE = required evidence absent; INVALID = contradictory input; NATIVE_ONLY = no justified common hard view or compatible unit. FULL, PARTIAL and UNKNOWN describe scope independently. Missing values are not zero. Main cells use four decimal places; rounding can display a small nonzero value as 0.0000. JSONL retains full precision.</p><p>FULL means completeness relative to the declared observed view, not whole-program extraction. The graph uses observed declared targets and excludes unresolved/external targets. Interface and abstract targets may receive providers. These are static represented calls, not network traffic or execution frequency. Missing signatures affect CHM; inactive reference policy affects ARI/PairPRF, independently of other metrics. No aggregate best model, cross-unit score, cross-project raw-value average, or post-hoc selection is calculated.</p>')
    parts.append('<h2 id="provenance">Provenance and limitations</h2>')
    parts.append(details('Implementation and actual request identity', {k:manifest.get(k,'Unavailable in this packet') for k in ('implementation','profile_id','request_manifest','request_artifact','effective_options','chd_name_policy')}))
    parts.append(details('Source snapshots and observed extraction coverage',manifest.get('projects',[])))
    parts.append(details('Consumed evidence identities',manifest.get('artifacts',[])))
    for run,c in representatives:
        if c.get('derivation'): parts.append(details(run['run_id']+' / '+c['candidate_id']+' collision receipt',c['derivation']))
    parts.append('</main></body></html>')
    return '\n'.join(parts)
