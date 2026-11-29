"""Packet-only grouped rendering for profile 1.3; no scalar substitutions."""
import csv
import json
from collections import Counter
from html import escape
from pathlib import Path
from statistics import median
from .contracts import METHODS, require
from .presentation import PROJECTS, LABELS

COLUMNS = ('SM', 'ICP', 'IFN', 'NED', 'CHD', 'CHM', 'ARI', 'Precision', 'Recall', 'F1')
GROUPS = (
    ('Class-Level Structure and Size', COLUMNS[:4]),
    ('Service-Level Cohesion', COLUMNS[4:6]),
    ('Same-System Reference Agreement', COLUMNS[6:]),
)
HEADINGS = {'ICP': 'Static ICP', 'Precision': 'Pair Precision', 'Recall': 'Pair Recall', 'F1': 'Pair F1'}

def column(row):
    return {'precision': 'Precision', 'recall': 'Recall', 'f1': 'F1'}.get(row.get('component'), row['family'])

def index_rows(manifest, rows):
    indexed = {}
    for row in rows:
        view = manifest['views'][row['view_id']]
        key = (row['run_id'], row['candidate_id'], view['policy'], column(row))
        require(key not in indexed, 'DUPLICATE_REPORT_CELL', str(key))
        indexed[key] = row
    return indexed

def selected_rows(manifest, rows, representative=True):
    indexed = index_rows(manifest, rows); result = []
    runs = {r['run_id']: r for r in manifest['runs']}
    for cat in manifest['catalog']:
        # An interrupted run can have catalog entries before its run receipt.
        if cat['run_id'] not in runs: continue
        if representative and not cat['representative']: continue
        cells = {c: indexed.get((cat['run_id'], cat['candidate_id'], 'fixed_reference_v1' if c in COLUMNS[6:] else 'full', c)) for c in COLUMNS}
        result.append((runs[cat['run_id']], cat, cells))
    if representative:
        present = {r['run_id'] for r, _, _ in result}
        for run in runs.values():
            if run['run_id'] not in present:
                result.append((run, {'candidate_id': None, 'representative': False, 'role': 'NO_REPRESENTATIVE'}, dict.fromkeys(COLUMNS)))
    subjects = list(PROJECTS) + sorted(set(r['subject_id'] for r in runs.values()) - set(PROJECTS))
    return sorted(result, key=lambda x: (subjects.index(x[0]['subject_id']), METHODS.index(x[0]['method_id']), str(x[1]['candidate_id'])))

def format_cell(row, notes=None):
    if row is None: return 'No representative'
    if row.get('value') is not None:
        value = row['value']; text = '0' if value == 0 else format(value, '.6g')
        return text + ('\u2020' if row.get('evidence_flags') else '')
    reason = row.get('reason_code') or row['status']
    if reason == 'SINGLE_SERVICE_BASELINE_UNDEFINED': return 'Undefined (K=1)'
    state = {'UNDEFINED': 'Undefined', 'UNAVAILABLE': 'Unavailable', 'NATIVE_ONLY': 'Native only', 'INVALID': 'Invalid'}[row['status']]
    if notes is None: return state + ': ' + reason
    notes.setdefault(reason, 'N' + str(len(notes) + 1))
    return state + ' [' + notes[reason] + ']'

def context(manifest, run, cat, cells):
    def view(c): return manifest['views'].get((cells[c] or {}).get('view_id'), {})
    entity, operation, ref = view('SM'), view('CHD'), view('ARI')
    sizes = list((entity.get('sizes') or {}).values())
    support = (cells['CHD'] or {}).get('support', {})
    return {'run_id': run['run_id'], 'method': LABELS[run['method_id']], 'candidate_id': cat['candidate_id'],
        'native_K': len(cat['native_active_services']) if 'native_active_services' in cat else None,
        'requested_K': cat.get('metadata', {}).get('requested_k'), 'class_K': entity.get('K_active'),
        'cohesion_K': operation.get('K_active'), 'structural_unit': entity.get('unit'), 'TYPE_assigned': entity.get('assigned_count'),
        'TYPE_base': entity.get('base_count'), 'TYPE_scored': entity.get('scored_count'),
        'class_size_min': min(sizes) if sizes else None, 'class_size_median': median(sizes) if sizes else None,
        'class_size_max': max(sizes) if sizes else None, 'operations_assigned': operation.get('assigned_count'),
        'operations_scored': operation.get('scored_count'), 'operations_base': operation.get('base_count'),
        'zero_operation_services': support.get('services_with_zero_operations'),
        'singleton_operation_services': support.get('services_with_one_operation'),
        'operation_pairs': support.get('operation_pair_count'), 'reference_assigned': ref.get('assigned_count'),
        'reference_scored': ref.get('scored_count'), 'reference_base': ref.get('base_count'),
        'condition': run.get('condition'), 'selection_policy': cat.get('metadata', {}).get('selection_policy')}

def matrix_records(manifest, rows, representative):
    result = []
    for run, cat, cells in selected_rows(manifest, rows, representative):
        record = {k: run.get(k) for k in ('subject_id', 'method_id', 'run_id', 'source_snapshot_id')}
        record.update(candidate_id=cat['candidate_id'], representative=cat['representative'], role=cat['role'])
        record.update({c: (cells[c] or {}).get('value') for c in COLUMNS})
        for c in COLUMNS:
            row = cells[c] or {}
            for key in ('status', 'reason_code', 'scope_status', 'evidence_flags', 'main_table_eligible', 'summary_eligible', 'result_id', 'view_id'):
                value = row.get(key)
                record[c+'__'+key] = json.dumps(value) if isinstance(value, list) else value
        record.update({k: v for k, v in context(manifest, run, cat, cells).items() if k not in record})
        result.append(record)
    return result

def write_tables(out, manifest, rows):
    out = Path(out)
    for name, representative in (('representative_matrix.csv', True), ('candidate_matrix.csv', False)):
        records = matrix_records(manifest, rows, representative)
        with (out/name).open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0]) if records else ['run_id', 'candidate_id', *COLUMNS])
            writer.writeheader(); writer.writerows(records)
    diagnostics = [r for r in rows if manifest['views'][r['view_id']]['policy'] == 'assigned_only_v1']
    if diagnostics:
        with (out/'partial_diagnostics.csv').open('w', encoding='utf-8', newline='') as handle:
            fields = ['run_id', 'candidate_id', 'family', 'value', 'status', 'scope_status', 'main_table_eligible', 'result_id']
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction='ignore'); writer.writeheader(); writer.writerows(diagnostics)

def render_alignment(manifest, rows):
    def esc(value): return escape(str(value), quote=True)
    def table(headers, body):
        return '<table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(x if x is not None else '-')+'</td>' for x in line)+'</tr>' for line in body)+'</tbody></table>'
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8"><title>Mono2Micro - Profile 1.3</title><style>body{font:15px/1.45 system-ui;color:#17394e;max-width:1150px;margin:36px auto;padding:0 24px}h1{font-size:30px}h2{margin-top:34px}h3{margin-top:24px}table{border-collapse:collapse;width:100%;margin:14px 0}th,td{text-align:left;padding:9px;border-bottom:1px solid #ccd8df}th{background:#eaf2f7}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px}.note{color:#425563}details{margin:14px 0}</style><main><h1>Mono2Micro - Java Saved-Output Results, Profile 1.3</h1><p>Class-level structure and size; service-level cohesion; conditional reference agreement.</p>']
    parts.append('<p>'+esc(manifest['profile_id'])+'; evaluator '+esc(manifest['evaluator_version'])+'. '+str(len(manifest['runs']))+' runs, '+str(len(manifest['catalog']))+' saved candidates, '+str(len(rows))+' scalar records (including separate diagnostics).</p>')
    parts.append('<p>SM: directed binary class density; Static ICP: boundary fraction after 1+ln(c) on positive aggregated class pairs; IFN: receiving provider classes per service. NED is the secondary inclusive 5-20 class-mass measure. CHD/CHM are service-macro operation cohesion; CHM depends on complete signatures. Reference scores compare fixed existing AI responsibility labels where supplied, not human-validated architecture. No ranking or cross-system aggregate is calculated.</p><p>Native assignments, saved selections, training and parser outputs are preserved. K=1 SM and zero-weight ICP stay undefined. \u2020 marks formula-defined cohesion with evidence flags; exact counts and eligibility remain in the packet.</p>')
    selected = selected_rows(manifest, rows)
    for project in dict.fromkeys(run['subject_id'] for run, _, _ in selected):
        group = [x for x in selected if x[0]['subject_id'] == project]; notes = {}
        parts.append('<section><h2>'+esc(PROJECTS.get(project, project))+'</h2>')
        for heading, columns in GROUPS:
            parts.append('<h3>'+heading+'</h3>'+table(['Method', *[HEADINGS.get(c, c) for c in columns]], [[LABELS[run['method_id']], *[format_cell(cells[c], notes) for c in columns]] for run, cat, cells in group]))
        for reason, key in notes.items(): parts.append('<p class="note">'+key+': '+esc(reason)+'</p>')
        contexts = [context(manifest, *entry) for entry in group]
        fields = ('method','candidate_id','native_K','class_K','cohesion_K','TYPE_assigned','TYPE_base','TYPE_scored','class_size_min','class_size_median','class_size_max')
        parts.append('<h3>Candidate and class context</h3>'+table(fields, [[r[k] for k in fields] for r in contexts]))
        fields = ('method','operations_assigned','operations_scored','operations_base','zero_operation_services','singleton_operation_services','operation_pairs','reference_assigned','reference_scored','reference_base')
        parts.append('<h3>Operation and fixed-reference context</h3>'+table(fields, [[r[k] for k in fields] for r in contexts]))
        parts.append('<details><summary>Saved conditions, evidence flags and support</summary><pre>'+esc(json.dumps([{'context':ctx,'metrics':cells} for ctx, (_,_,cells) in zip(contexts,group)],indent=2))+'</pre></details></section>')
    partial = [r for r in rows if manifest['views'][r['view_id']]['policy'] == 'assigned_only_v1']
    parts.append('<h2>Partial hard diagnostics - excluded from the main tables and summaries</h2>'+table(['Run','Candidate','Metric','Value / status','Scope'], [[r['run_id'],r['candidate_id'],column(r),format_cell(r),r['scope_status']] for r in partial]))
    parts.append('<details><summary>All saved candidates in the same metric order</summary>')
    parts.append(table(['Run','Candidate',*COLUMNS], [[run['run_id'],cat['candidate_id'],*[format_cell(cells[c]) for c in COLUMNS]] for run,cat,cells in selected_rows(manifest,rows,False)]))
    parts.append('</details></main></html>')
    return ''.join(parts)
