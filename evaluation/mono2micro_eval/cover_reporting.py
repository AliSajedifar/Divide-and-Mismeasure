"""Offline presentation of the native-cover packet, without rescoring."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
from .contracts import METHODS, require
from .presentation import esc, table, details, PROJECTS, LABELS, label
from .packet import validate_packet
from .reporting import write_json

FAMILIES = ('SM','ICP','IFN','CHD','CHM','NED','Omega','precision','recall','f1')
HEADERS = ('SM-incidence','ICP-incidence','IFN-incidence','CHD-cover','CHM-cover','NED-TYPE-cover','Omega (ARI on disjoint covers)','Pair precision','Pair recall','Pair F1')
REFERENCE_TITLE = 'Agreement with frozen AI single-responsibility business labels (TYPE)'


def compact_support(support):
    """Keep denominators visible; large per-service blocks remain in canonical JSON."""
    large={'incidence_blocks','operation_sizes','provider_counts','service_contributions','operation_pairs_per_service','sizes','active_services'}
    compact={k:v for k,v in support.items() if k not in large}
    for field in ('operation_sizes','sizes'):
        if field in support:compact[field+'_frequency']=dict(sorted(Counter(support[field].values()).items()))
    compact['full_support_location']='results.jsonl, keyed by result_id'
    return compact


def matrices(manifest, rows):
    indexed = defaultdict(dict)
    for row in rows:
        key = row['run_id'], row['candidate_id']
        require(row['family'] not in indexed[key], 'DUPLICATE_COVER_REPORT_RESULT')
        indexed[key][row['family']] = row
    runs = {r['run_id']: r for r in manifest['runs']}
    records = []
    for candidate in manifest['catalog']:
        run = runs[candidate['run_id']]
        record = {k:run[k] for k in ('run_id','subject_id','method_id','source_snapshot_id')}
        record.update({k:candidate[k] for k in ('candidate_id','role','representative','native_membership_records','native_membership_fingerprint')})
        record.update(profile_id=manifest['profile_id'], **candidate.get('coverage',{}))
        key = record['run_id'], record['candidate_id']
        for family in FAMILIES:
            row = indexed[key].get(family)
            if not row: continue
            for field in ('value','status','reason_code','metric_id','scope_status','assignment_scope_status','scoring_population_policy','is_convention','convention_code','view_id','result_id','comparability_key'):
                record[family+'__'+field] = row.get(field)
            view=manifest['views'][row['view_id']]
            record[family+'__assigned_count']=view.get('assigned_count',view['scored_count'])
            record[family+'__scored_count']=view['scored_count']
            record[family+'__base_count']=view['base_count']
            record[family+'__support']=compact_support(row['support'])
        records.append(record)
    records.sort(key=lambda r:(list(PROJECTS).index(r['subject_id']) if r['subject_id'] in PROJECTS else len(PROJECTS),r['subject_id'],METHODS.index(r['method_id']) if r['method_id'] in METHODS else len(METHODS),r['candidate_id']))
    return records,indexed


def counts(rows):
    return {name:{'rows':len(selected),'numeric':sum(r['value'] is not None for r in selected),
                  'conventions':sum(r.get('is_convention',False) for r in selected),
                  'scope_counts':dict(Counter(r['scope_status'] for r in selected))}
            for name,selected in [('all_candidates',rows),('representatives',[r for r in rows if r['representative']])]}


def render_cover(manifest, rows):
    records,indexed=matrices(manifest,rows)
    def who(record):
        return '<b>'+esc(label(record['method_id'],LABELS))+'</b><small>'+esc(record['candidate_id']+' / '+record['role'])+'</small>'
    def cell(record,family):
        row=indexed[record['run_id'],record['candidate_id']].get(family)
        if not row:return 'Not requested'
        if row['value'] is None:return esc(row['status'])+'<small>'+esc(row['reason_code'])+'</small>'
        scope=' A' if row.get('assignment_scope_status')=='INCOMPLETE' or row['scope_status']=='ASSIGNED_COVER' else ''
        convention='&#8224;' if row['is_convention'] else ''
        return '<span class="number">'+format(row['value'],'.6g')+scope+convention+'</span>'+(('<small>'+esc(row['convention_code'])+'</small>') if row['is_convention'] else '')
    def coverage(record):
        return [who(record),*[esc(record.get(k,'Unknown')) for k in ('native_K','K_op','TYPE_cover_K')],
                *[esc(str(record.get(a,'?'))+'/'+str(record.get(b,record.get('base_native_entities','?')))) for a,b in [('assigned_native_entities','canonical_base_in_native_unit'),('assigned_TYPEs','base_TYPEs'),('assigned_operations','base_operations'),('assigned_reference_entities','reference_n')]],
                esc(record.get('serialized_native_axis_count') or 'Not recorded'),
                esc(record.get('split_TYPE_count','Unknown')),esc(', '.join(record.get('native_groups_outside_operation_panel') or []) or 'None')]
    def panel(selected,title,families):
        return '<h3>'+esc(title)+'</h3>'+table(['Method / saved candidate',*[HEADERS[FAMILIES.index(f)] for f in families]],[[who(r),*[cell(r,f) for f in families]] for r in selected])
    parts=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Mono2Micro native-cover measurements</title>',
        '<style>body{background:#f5f7f9;color:#203042;font:14px/1.5 system-ui;margin:0}main{max-width:1500px;padding:28px;margin:auto}h1,h2{color:#205775}h3{font-size:16px;margin-top:24px}table{border-collapse:collapse;width:100%;background:white}th,td{padding:9px;text-align:left;vertical-align:top;border-bottom:1px solid #dde5ea}th{background:#e7eef3}small{display:block;font-size:11px;color:#526475;overflow-wrap:anywhere}.number{font-variant-numeric:tabular-nums}details{margin:14px 0}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:11px}.table-wrap{overflow-x:auto}nav a{margin-right:18px}.notice{padding:16px;border-left:3px solid #37728d;background:#e7f1f6}section{margin-top:38px}code{overflow-wrap:anywhere}</style><main>',
        '<h1>Mono2Micro native-cover measurements</h1><p>Profile <code>mono2micro_native_cover_v1</code> Â· evaluator '+esc(manifest['evaluator_version'])+'</p>',
        '<p class="notice">These measurements retain saved overlapping memberships and known omissions. Operation incidence measures describe potential membership structure, not observed deployment routing. The reference is frozen AI business labeling, not architectural ground truth. Historical profile 1.2 is preserved separately. No overall ranking is implied.</p>',
        '<p><b>Structural Modularity (SM) - operation incidence</b> is the first numeric measure. <b>A - incomplete assignment:</b> intrinsic arithmetic uses the assigned cover. Reference scoring is complete over the fixed pair population, including known-empty predictions; A does not shrink that denominator. <b>&#8224; Convention:</b> a known denominator or population degeneracy, with its code shown. Numbers are rounded only for display.</p>',
        details('Numerical completeness',counts(rows)),
        '<details><summary>Formula denominators and conventions</summary><p>SM averages internal pair density over K_op and ordered external density over K_op(K_opâˆ’1), using service operation counts n_i squared or n_i n_j. K_op=1 has a zero-baseline convention with internal density retained in support. ICP divides boundary log1p incidence weight by total incidence weight; log1p is applied to each original positive operation-pair count before membership expansion. Known zero included weight yields convention zero. IFN divides distinct receiver-operation/service incidences by K_op.</p><p>CHD and CHM average unordered operation-pair similarities within each service and then average services equally. A singleton service contributes one; all-singleton services or no lexical evidence carry explicit conventions. NED divides TYPE-membership mass outside inclusive sizes 5â€“20 by all TYPE-membership mass.</p><p>Reference C=n(nâˆ’1)/2 is fixed per subject. Omega=(C Aâˆ’S)/(CÂ²âˆ’S), with equal-share count A and shared-count histogram product S. Exact degenerate agreement yields convention one. Pair precision uses TP+FP, recall TP+FN, and F1 2TP+FP+FN; known zero denominators yield convention zero. Missing evidence never uses these branches. Exact supports for each cell appear in candidate detail and JSON/CSV.</p></details>',
        '<nav>'+''.join('<a href="#'+esc(s)+'">'+esc(label(s,PROJECTS))+'</a>' for s in dict.fromkeys(r['subject_id'] for r in records))+'</nav>']
    for subject in dict.fromkeys(r['subject_id'] for r in records):
        all_subject=[r for r in records if r['subject_id']==subject];selected=[r for r in all_subject if r['representative']]
        parts.append('<section id="'+esc(subject)+'"><h2>'+esc(label(subject,PROJECTS))+'</h2>')
        protocols=sorted({r['protocol_version'] for r in manifest['reference']['records'] if r['subject']==subject})
        parts.append('<p>Fixed AI reference n='+str(manifest['reference']['selection_counts'][subject])+'. Source labeling protocol: '+esc(', '.join(protocols))+'.'+(' FoodFrenzy retains its same-reviewer pilot comparison provenance.' if subject=='foodfrenzy' else '')+'</p>')
        parts.append(table(['Method / saved candidate','Native K','K_op','TYPE-cover K','Assigned / canonical base in native unit','TYPE assigned / base','Operation assigned / base','Reference assigned / fixed n','Serialized native axis','Split TYPEs','Native groups outside operation panel'],[coverage(r) for r in selected]))
        parts.append(panel(selected,'Named-operation incidence and cover cohesion',FAMILIES[:5]))
        parts.append(panel(selected,'TYPE-size panel',('NED',)))
        parts.append(panel(selected,REFERENCE_TITLE,FAMILIES[6:]))
        parts.append('<details><summary>All '+str(len(all_subject))+' saved candidates, including marked initialization cuts</summary>')
        parts.append(table(['Method / saved candidate','Recorded representative',*HEADERS],[[who(r),str(r['representative']),*[cell(r,f) for f in FAMILIES]] for r in all_subject]))
        for record in all_subject:
            values=indexed[record['run_id'],record['candidate_id']]
            parts.append(details(label(record['method_id'],LABELS)+' / '+record['candidate_id']+' â€” coverage and exact support',
                {'coverage':{k:v for k,v in record.items() if '__' not in k},'cells':{f:{**{k:r.get(k) for k in ('value','scope_status','is_convention','convention_code','metric_id','result_id','comparability_key')},'support':compact_support(r['support'])} for f,r in values.items()}}))
        parts.append('</details></section>')
    parts.append(details('Reference exclusions and packet provenance',{'reference_policy':manifest['reference']['policy_id'],
        'reference_source_sha256':manifest['reference']['source_csv_sha256'],'reference_projection_sha256':manifest['reference']['projection_sha256'],
        'excluded_source_rows':len(manifest['reference']['exclusions']),'profile_sha256':manifest['profile_sha256'],
        'implementation_fingerprint':manifest['implementation']['source_fingerprint'],'identity_overlay':manifest['identity_overlay']}))
    parts.append('</main></html>')
    return ''.join(parts)


def export_cover_tables(out,manifest,rows,html=None):
    out=Path(out);records,_=matrices(manifest,rows)
    fieldnames=list(dict.fromkeys(k for r in records for k in r))
    for name,selected in [('representative_matrix.csv',[r for r in records if r['representative']]),('candidate_matrix.csv',records)]:
        with (out/name).open('w',encoding='utf-8',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=fieldnames);writer.writeheader()
            writer.writerows({k:json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':')) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in selected)
    (out/'report.html').write_text(html if html is not None else render_cover(manifest,rows),encoding='utf-8')
    return counts(rows)


def write_cover_packet(out,manifest,rows):
    validate_packet(manifest, rows)
    out=Path(out)
    with (out/'results.jsonl').open('w',encoding='utf-8',newline='\n') as stream:
        for row in rows:stream.write(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n')
    export_cover_tables(out,manifest,rows)
    write_json(out/'manifest.json',manifest)
