"""Compact packet-only reporting for the explicit campaign panels."""
import csv
import html
import json
from collections import defaultdict

ORDER = {'source_entity':['SM','ICP','IFN','NED-R','CHD','CHM'],
         'common_operation':['SM_method','ICP_method','IFN_method','NED-R_method','CHD_method','CHM_method_full'],
         'java_classic_size':['NED-classic'], 'fixed_typed_cohesion':['CHM_fixed_typed'],
         'operation_fixed_typed':['CHM_method_fixed_typed'],
         'native_cover':['NED-R_cover','CHD_cover','CHM_cover_full','CHM_cover_fixed_typed']}


def panel_records(manifest, rows):
    grouped = defaultdict(dict)
    for r in rows:
        key = (r['subject_id'],r['method_id'],r['candidate_id'],r['condition'],r['panel'],r['scope_policy'],r['run_id'])
        grouped[key][r['family']] = r
    for key, values in sorted(grouped.items()):
        subject, method, candidate, condition, panel, scope, run_id = key
        first = next(iter(values.values())); v = manifest['views'][first['view_id']]
        row = dict(subject_id=subject, method_id=method, candidate_id=candidate, condition=condition,
                   panel=panel, scope=scope, run_id=first['run_id'], unit=v['unit'],
                   base_count=v['base_count'], scored_count=v['scored_count'], K=v['K_active'])
        for f in ORDER[panel]:
            r = values.get(f)
            row[f] = r['value'] if r else None
            row[f+'_status'] = r['status'] if r else 'NOT_REQUESTED'
            row[f+'_reason'] = r['reason_code'] if r else None
            row[f+'_scope'] = r['scope_status'] if r else None
        yield row


def write_panel_csv(path, manifest, rows):
    records = list(panel_records(manifest,rows))
    fields = list(dict.fromkeys(k for r in records for k in r))
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)


def render_dual(manifest, rows):
    esc=lambda x: html.escape(str(x))
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><title>Batch 1 dual-view results</title>',
        '<style>body{font:15px system-ui;margin:32px;color:#172b3a}table{border-collapse:collapse;width:100%;margin:18px 0}th,td{border:1px solid #ccd5df;padding:7px;text-align:left}th{background:#e7eef5}td{vertical-align:top}small{color:#516273}details{margin:18px 0}</style>',
        '<h1>Dual views and relative size</h1>',
        '<p>Reference agreement was not requested (CAMPAIGN_REFERENCE_PANEL_DISABLED). Native selections are preserved. Paired views are not independent runs.</p>',
        '<p>NED-R describes relative entity-mass balance. One service, all singletons and equal sizes can yield zero; this does not establish useful granularity. No composite or cross-panel ranking is defined.</p>']
    runs = {run["run_id"]: run for run in manifest["runs"]}
    records=list(panel_records(manifest,rows))
    for subject in sorted({r['subject_id'] for r in records}):
        parts.append('<h2>'+esc(subject)+'</h2>')
        typed=manifest['typed_scopes'].get(subject,{})
        parts.append('<p>Fixed typed operations: '+esc(typed.get('typed_count'))+' / '+esc(typed.get('total_count'))+'. Full CHM and restricted CHM remain separate.</p>')
        for panel, metrics in ORDER.items():
            chosen=[r for r in records if r['subject_id']==subject and r['panel']==panel]
            if not chosen: continue
            parts.append('<h3>'+esc(panel.replace('_',' '))+'</h3><table><thead><tr><th>Run / candidate</th><th>Method / condition / scope</th><th>Unit; K; scored/base</th>'+''.join('<th>'+esc(f)+'</th>' for f in metrics)+'</tr></thead><tbody>')
            for r in chosen:
                cells=[]
                for f in metrics:
                    value=r.get(f)
                    text=format(value,'.6g') if value is not None else r[f+'_status']+': '+str(r[f+'_reason'])
                    cells.append('<td>'+esc(text)+'<br><small>'+esc(r[f+'_scope'])+'</small></td>')
                identity = esc(r['run_id']) + ' / ' + esc(r['candidate_id'])
                seed = runs[r['run_id']].get('seed')
                if seed is not None:
                    identity += '<br><small>Seed ' + esc(seed) + '</small>'
                parts.append('<tr><td>'+identity+'</td><td>'+esc(r['method_id']+' / '+r['condition']+' / '+r['scope'])+'</td><td>'+esc(f"{r['unit']}; {r['K']}; {r['scored_count']}/{r['base_count']}")+'</td>'+''.join(cells)+'</tr>')
            parts.append('</tbody></table>')
    for title,key in [('Mo2oM-Overlap (native soft scores + recorded threshold)','native_overlap'),('MAGNET source projection context','projections')]:
        parts.append('<h2>'+esc(title)+'</h2>')
        for run,record in manifest.get(key,{}).items():
            parts.append('<details><summary>'+esc(run)+'</summary><pre>'+esc(json.dumps(record,indent=2))+'</pre></details>')
    parts.append('</html>')
    return ''.join(parts)
