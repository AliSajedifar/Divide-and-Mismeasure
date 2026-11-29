"""Packet-only descriptive matrices; historical results are never rewritten."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from .artifacts import strict_json
from .contracts import InputError, PreflightError, require
from .presentation import esc, table, details, PROJECTS, LABELS, label
from .packet import load_packet
from .reporting import render_report

COMPONENTS = ('SM', 'ICP', 'IFN', 'CHD', 'CHM', 'NED', 'ARI', 'precision', 'recall', 'f1')


def display_cells(manifest, rows):
    """Only the explicitly permitted same-family assigned-only counterpart can fill a display."""
    views = manifest['views']
    indexed = {}
    for row in rows:
        view = views[row['view_id']]
        key = (row['run_id'], row['candidate_id'], view['panel'], view['policy'], row['family'], row.get('component'))
        require(key not in indexed, 'AMBIGUOUS_REPORT_COUNTERPART', str(key))
        indexed[key] = row
    cells = []
    for key, original in indexed.items():
        view = views[original['view_id']]
        if view['policy'] == 'assigned_only_v1':
            continue
        selected = original
        if view['policy'] == 'full' and original.get('reason_code') == 'INCOMPLETE_HARD_ASSIGNMENT':
            partial = indexed.get((*key[:3], 'assigned_only_v1', *key[4:]))
            if partial and partial['status'] == 'VALUE' and partial.get('value') is not None:
                pv = views[partial['view_id']]
                require(pv['unit'] == view['unit'] and partial['metric_id'] == original['metric_id']
                        and partial['profile_version'] == original['profile_version']
                        and pv['base_population'] == view['base_population']
                        and partial['scope_status'] == 'PARTIAL' and not partial['main_table_eligible'],
                        'INCOMPATIBLE_REPORT_COUNTERPART', partial['result_id'])
                selected = partial
        sv = views[selected['view_id']]
        cells.append({
            'run_id': original['run_id'], 'candidate_id': original['candidate_id'],
            'column': original.get('component') or original['family'],
            'panel': sv['panel'], 'unit': sv['unit'], 'value': selected.get('value'),
            'status': selected['status'], 'scope_status': selected['scope_status'],
            'result_id': selected['result_id'], 'original_result_id': original['result_id'],
            'original_status': original['status'], 'full_view_blocker': original.get('reason_code'),
            'reason_code': selected.get('reason_code'), 'view_id': selected['view_id'], 'policy': sv['policy'],
            'metric_id': selected['metric_id'], 'profile_version': selected['profile_version'],
            'main_table_eligible': selected['main_table_eligible'],
            'comparability_group': selected['comparability_key'],
            'base_count': sv['base_count'], 'scored_count': sv['scored_count'],
            'base_population': sv['base_population'], 'scored_population': sv['scored_population'],
            'count_mode': selected.get('count_mode'), 'is_convention': False,
        })
    return cells


def completion(cells, supplementary=()):
    full = sum(c['value'] is not None and c['scope_status'] == 'FULL' for c in cells)
    partial = sum(c['value'] is not None and c['scope_status'] == 'PARTIAL' for c in cells)
    numbers = sum(c['value'] is not None for c in cells)
    return {'requested_cells': len(cells), 'rows_generated': len(cells),
            'numeric_full_cells': full, 'numeric_partial_cells': partial,
            'numeric_convention_cells': 0, 'numbers_available_on_described_scopes': numbers,
            'main_table_eligible_numeric_cells': sum(c['value'] is not None and c['main_table_eligible'] for c in cells),
            'numeric_new_variant_cells': sum(r.get('value') is not None for r in supplementary),
            'remaining_nonvalue_cells': len(cells)-numbers}


def matrices(manifest, rows, supplementary=()):
    cells = display_cells(manifest, rows)
    by_candidate = defaultdict(dict)
    for c in cells:
        key = (c['run_id'], c['candidate_id'])
        require(c['column'] not in by_candidate[key], 'AMBIGUOUS_REPORT_COLUMN')
        by_candidate[key][c['column']] = c
    extras = defaultdict(list)
    for row in supplementary:
        extras[row['run_id'], row['candidate_id']].append(row)
    runs = {r['run_id']: r for r in manifest['runs']}
    result = []
    for candidate in manifest['catalog']:
        key = candidate['run_id'], candidate['candidate_id']
        run = runs[candidate['run_id']]
        entity = next((v for v in manifest['views'].values() if v.get('native_descriptor_ref') == '/'.join(key)
                       and v['panel'] == 'entity' and v['policy'] == 'full'), {})
        record = {k: run.get(k) for k in ('subject_id', 'method_id', 'run_id', 'condition', 'source_snapshot_id')}
        record.update(candidate_id=candidate['candidate_id'], role=candidate['role'],
                      representative=candidate['representative'], scheduling_state=candidate['scheduling_state'],
                      structural_unit=candidate['unit'], native_K=len(candidate.get('native_active_services', [])),
                      requested_K=candidate.get('metadata', {}).get('requested_k'), hard_K=entity.get('K_active'),
                      nonempty_projected_cover_K=None)
        for col, c in by_candidate[key].items():
            for field, value in c.items():
                if field not in ('run_id', 'candidate_id', 'column'):
                    record[col+'_'+field] = value
        for row in extras[key]:
            prefix = row['metric_id']
            for field in ('value', 'status', 'reason_code', 'profile_id', 'view_id', 'unit', 'result_id'):
                record[prefix+'_'+field] = row.get(field)
            if row['metric_id'].startswith('NED_owner_type_cover'):
                record['nonempty_projected_cover_K'] = row['support'].get('nonempty_cover_K')
        result.append(record)
    rep_keys = {(c['run_id'], c['candidate_id']) for c in manifest['catalog'] if c['representative']}
    counts = {'all_candidates': completion(cells, supplementary),
              'representatives': completion([c for c in cells if (c['run_id'],c['candidate_id']) in rep_keys],
                                           [r for r in supplementary if (r['run_id'],r['candidate_id']) in rep_keys]),
              'base_status_counts': dict(Counter(r['status'] for r in rows if manifest['views'][r['view_id']]['policy'] != 'assigned_only_v1')),
              'diagnostic_status_counts': dict(Counter(r['status'] for r in rows if manifest['views'][r['view_id']]['policy'] == 'assigned_only_v1'))}
    return result, cells, counts


def render_wide(records, cells, counts, identities, supplementary=()):
    lookup = defaultdict(dict)
    for c in cells: lookup[c['run_id'], c['candidate_id']][c['column']] = c
    def identity(r):
        return esc(label(r['subject_id'], PROJECTS)+' / '+label(r['method_id'], LABELS))+'<small>'+esc(r['candidate_id']+' / '+r['role'])+'</small>'
    def cell(r, col):
        c = lookup[r['run_id'], r['candidate_id']].get(col)
        if not c: return 'Not requested'
        title = f"{c['value']:.6g} [{c['scope_status']}]" if c['value'] is not None else c['status']
        body = '<b>'+esc(title)+'</b><small>'+esc(f"{c['unit']}; {c['scored_count']}/{c['base_count']}; {c['policy']}")+'</small>'
        if c['full_view_blocker']: body += '<small>'+esc(c['full_view_blocker'])+'</small>'
        return body+details('IDs, coverage and comparison group', {k:v for k,v in c.items() if k not in ('run_id','candidate_id','column')})
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mono2Micro Batch 1 descriptive results</title>',
        '<style>body{margin:0;background:#f5f7fa;color:#1c2939;font:14px/1.5 system-ui}main{max-width:1450px;margin:auto;padding:28px}h1,h2{color:#235c82}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;background:white}td,th{padding:9px;vertical-align:top;border-bottom:1px solid #dce3ea;text-align:left}th{background:#e8eef4}small{display:block;color:#4b5b6d;overflow-wrap:anywhere}details{margin:8px 0}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px}.notice{padding:14px;background:#eaf1f7;border-left:3px solid #3a7197}nav a{margin-right:18px}</style><main>',
        '<h1>Mono2Micro: Batch 1 descriptive results</h1><p class="notice">Historical profile 1.2 remains unchanged. PARTIAL values describe reduced populations and retain their original result IDs and full-view blockers. Full values are comparable only within their recorded comparison groups. Supplementary membership-mass NED is a different measurement. No ranking or aggregate quality score is implied.</p>',
        '<nav><a href="#representatives">Representatives</a><a href="#candidates">All saved candidates</a><a href="#supplementary">Supplementary sizes</a></nav>',
        '<h2>Numerical visibility</h2>'+table(['Population','Requested cells','Full numbers','Partial numbers','Convention numbers','New variants (separate)','Remaining nonvalues'],
        [[esc(name), *[str(v[k]) for k in ('requested_cells','numeric_full_cells','numeric_partial_cells','numeric_convention_cells','numeric_new_variant_cells','remaining_nonvalue_cells')]] for name,v in counts.items() if name in ('representatives','all_candidates')]),
        '<p>Rows generated, numbers available on described scopes, and compatible full-view values are separate concepts. Added variants never fill the historical denominator. Blank requested K means the packet does not record it; native K never substitutes for hard K.</p>',
        details('Packet identities and counts', dict(identities=identities, counts=counts))]
    for name, selected in [('representatives',[r for r in records if r['representative']]),('candidates',records)]:
        parts.append('<h2 id="'+name+'">'+('Recorded representatives' if name=='representatives' else 'All saved candidates, including initialization')+'</h2>')
        parts.append(table(['Project / method / candidate','Representative','Native K','Requested K','Active hard K','Nonempty owner-TYPE cover K'],
            [[identity(r),str(r['representative']),*[esc(r[k]) if r[k] is not None else 'Not established / not recorded' for k in ('native_K','requested_K','hard_K','nonempty_projected_cover_K')]] for r in selected]))
        for title, cols, panelrows in [*(('Structural '+unit,('SM','ICP','IFN'),[r for r in selected if r['structural_unit']==unit]) for unit in sorted({r['structural_unit'] for r in selected})),
                                      ('Named-operation cohesion',('CHD','CHM'),selected),('Historical size',('NED',),selected),('Conditional reference',('ARI','precision','recall','f1'),selected)]:
            parts.append('<details open><summary>'+esc(title)+'</summary>'+table(['Project / method / candidate',*cols],[[identity(r),*[cell(r,c) for c in cols]] for r in panelrows])+'</details>')
    parts.append('<h2 id="supplementary">Supplementary membership-weighted sizes</h2><p>Native-axis and owner-TYPE covers are distinct units. Membership mass can count one entity in several services. These measurements are not complete hard TYPE NED.</p>')
    parts.append(table(['Run / candidate','Metric / unit','Value','Sizes and support'], [[esc(r['run_id']+' / '+r['candidate_id']),esc(r['metric_id'])+'<small>'+esc(r['unit'])+'</small>',esc(r['value'] if r['value'] is not None else r['status']),details('Support and provenance',r)] for r in supplementary]))
    parts.append('</main></html>')
    return ''.join(parts)


def export_wide(packet, out, supplementary_path=None):
    out = Path(out)
    if out.exists(): raise PreflightError('OUTPUT_ALREADY_EXISTS',str(out))
    manifest, rows, identities = load_packet(packet)
    if manifest.get('study_policy'):
        if supplementary_path: raise PreflightError('SUPPLEMENTARY_NOT_APPLICABLE_TO_STUDY_POLICY')
        from .dual_reporting import write_panel_csv
        html = render_report(manifest, rows)
        out.mkdir(parents=True)
        write_panel_csv(out/'PANEL_RESULTS.csv', manifest, rows)
        (out/'report.html').write_text(html, encoding='utf-8')
        return {'result_rows': len(rows)}
    if manifest.get('profile_id') == 'mono2micro_static_candidate_v1.3':
        if supplementary_path: raise PreflightError('HISTORICAL_SUPPLEMENTARY_NOT_APPLICABLE_TO_PROFILE_1_3')
        from .alignment_reporting import write_tables
        html = render_report(manifest, rows)
        out.mkdir(parents=True)
        write_tables(out, manifest, rows)
        (out/'report.html').write_text(html, encoding='utf-8')
        representative_keys = {(c['run_id'], c['candidate_id']) for c in manifest['catalog'] if c['representative']}
        selected = [r for r in rows if (r['run_id'], r['candidate_id']) in representative_keys and manifest['views'][r['view_id']]['policy'] != 'assigned_only_v1']
        return {'result_rows': len(rows), 'representatives': {'requested_cells': len(selected), 'numeric_full_cells': sum(r['value'] is not None and r['scope_status'] == 'FULL' for r in selected)}}
    if manifest.get('profile_id') == 'mono2micro_native_cover_v1':
        if supplementary_path: raise PreflightError('SUPPLEMENTARY_NOT_APPLICABLE_TO_COVER_PROFILE')
        from .cover_reporting import export_cover_tables
        html = render_report(manifest, rows)
        out.mkdir(parents=True)
        return export_cover_tables(out,manifest,rows,html)
    supplementary = []
    if supplementary_path:
        try:
            extra, _ = strict_json(Path(supplementary_path).read_bytes())
            require(extra['schema_version'] == 'mono2micro_supplementary_size_v1', 'INVALID_SUPPLEMENTARY_PACKET')
            supplementary = extra['results']
            keys = {(c['run_id'], c['candidate_id']) for c in manifest['catalog']}
            snapshots = {r['run_id']: r.get('source_snapshot_id') for r in manifest['runs']}
            require(all((r['run_id'],r['candidate_id']) in keys and r['source_snapshot_id']==snapshots[r['run_id']] for r in supplementary), 'SUPPLEMENTARY_PACKET_IDENTITY_MISMATCH')
        except InputError as exc: raise PreflightError(exc.reason,exc.detail,exc.status) from exc
    try:
        records, cells, counts = matrices(manifest, rows, supplementary)
        html = render_wide(records,cells,counts,identities,supplementary)
    except InputError as exc: raise PreflightError(exc.reason,exc.detail,exc.status) from exc
    except (KeyError, TypeError, ValueError) as exc: raise PreflightError('INVALID_REPORT_PACKET', str(exc)) from exc
    out.mkdir(parents=True)
    fieldnames = list(dict.fromkeys(k for record in records for k in record))
    for name, selected in [('representative_matrix.csv',[r for r in records if r['representative']]),('candidate_matrix.csv',records)]:
        with (out/name).open('w',encoding='utf-8',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=fieldnames);writer.writeheader();writer.writerows(selected)
    (out/'report.html').write_text(html,encoding='utf-8')
    return counts
