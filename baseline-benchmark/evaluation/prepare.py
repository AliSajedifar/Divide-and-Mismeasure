"""Prepare optional operation evidence once; score later using only local files."""
import argparse
from collections import Counter
from pathlib import Path
from common.io import digest,read_json,write_json
from evaluation.contracts import saved_input, operation_view, InvalidEvidence, MissingEvidence, require
from evaluation.readers.support import Cache,sha256
from evaluation.readers import java_operations,go_operations,python_operations,javascript_operations
from evaluation.reporting import write_jsonl
from evaluation.dependencies import preparation_dependencies, prepared_reusable, reader_recipe

READERS=dict(java=java_operations,go=go_operations,python=python_operations,javascript=javascript_operations)


def prepare_subject(subject,evidence_root):
    data=read_json(subject['input_path']);manifest=read_json(subject['manifest_path'])
    saved_input(data,subject,manifest)
    require(sha256(subject['input_path'])==manifest['input_sha256'],'INPUT_FILE_HASH')
    universe={e['id']:e for e in data['entities']}
    root=Path(evidence_root)/subject['language']/subject['project'];root.mkdir(parents=True,exist_ok=True)
    cache=Cache(subject)
    analysis=list(cache.rows('analysis'))
    headers=list(cache.rows('header')) if 'header' in cache.receipt['selected_record_counts'] else []
    ops,inventories,metadata,traces=READERS[subject['language']].read(cache,universe,root)
    counts=Counter(o['owner_entity_id'] for o in ops)
    for u in inventories:inventories[u]['eligible_operation_count']=counts[u]
    missing_inventory=sum(r['state']!='complete' for r in inventories.values())
    missing_names=sum(o['simple_name'] is None for o in ops)
    missing_signatures=sum(o['signature'] is None for o in ops)
    for u,r in inventories.items():
        if r['state']=='complete' and r['eligible_operation_count']==0:
            traces.append(dict(category='known_zero',owner_entity_id=u,entity=universe[u],inventory=r));break
    view=dict(schema_version='mono2micro-evaluation-operation-view-v1',language=subject['language'],project=subject['project'],
              **{k:data[k] for k in ('input_id','population_id','artifact_set_id','entity_unit')},
              operation_scope_id='source_named_declared_v1',tokenizer_id='monoembed_simple_name_case_preserving_v1',
              inventories=inventories,metadata=metadata,eligible_operation_count=len(ops),
              missing_inventory_entity_count=missing_inventory,missing_name_count=missing_names,missing_signature_count=missing_signatures,
              chd_state='available' if not missing_inventory and not missing_names else 'unavailable',
              chm_state='available' if not missing_inventory and not missing_signatures else 'unavailable',
              scope_status='FULL' if not missing_inventory and not missing_names else 'UNKNOWN',
              native_selection=subject['native_selection'],analysis=analysis,headers=headers,
              provenance=dict(reader_recipe=reader_recipe(subject['language']),consumed_files=cache.consumed,intake_receipt=cache.receipt,
                 cache_assurance='Receipt binds native selection and completed family counts; fresh hashes identify current spool bytes, not an independently recorded historical spool digest'))
    operation_view(view,ops,data)
    write_jsonl(root/'operations.jsonl',sorted(ops,key=lambda o:o['operation_id']))
    view['operations_sha256']=sha256(root/'operations.jsonl')
    view['view_id']=digest(view)
    target=root/view['view_id'];target.mkdir(exist_ok=True)
    # Small complete evidence package; preparation cache remains outside the view.
    (target/'operations.jsonl').write_bytes((root/'operations.jsonl').read_bytes())
    write_json(target/'view.json',view);write_jsonl(target/'traces.jsonl',traces)
    return dict(language=subject['language'],project=subject['project'],view_path=str((target/'view.json').resolve()),
                view_id=view['view_id'],status='prepared',chd_state=view['chd_state'],chm_state=view['chm_state'],
                operation_count=len(ops),missing_inventory=missing_inventory,missing_names=missing_names,missing_signatures=missing_signatures,
                producing_provenance='current reader',reuse_dependencies=preparation_dependencies(subject))


def main():
    p=argparse.ArgumentParser();p.add_argument('--subjects',required=True);p.add_argument('--evidence-root',required=True);p.add_argument('--index',required=True)
    p.add_argument('--project',action='append');args=p.parse_args()
    subjects=read_json(args.subjects)
    if args.project:subjects=[s for s in subjects if s['project'] in args.project]
    subjects.sort(key=lambda s:(s['project']=='obojobo',s['entity_count'],s['project']))
    records=read_json(args.index) if Path(args.index).exists() else []
    for s in subjects:
        key=s['language'],s['project']
        old=next((r for r in records if (r['language'],r['project'])==key),None)
        try:
            if prepared_reusable(old,s):continue
            r=prepare_subject(s,args.evidence_root)
        except (InvalidEvidence,MissingEvidence,FileNotFoundError) as exc:
            r=dict(language=key[0],project=key[1],status='invalid' if isinstance(exc,InvalidEvidence) else 'unavailable',reason=str(exc))
        except Exception as exc:
            import traceback
            r=dict(language=key[0],project=key[1],status='operational_error',error_type=type(exc).__name__,traceback=traceback.format_exc())
        records=[old for old in records if (old['language'],old['project'])!=key]+[r]
        write_json(args.index,records);print(r,flush=True)


if __name__=='__main__':main()
