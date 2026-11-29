"""Source-level observed CALL/NEW view with a raw-record conservation ledger."""
from collections import Counter
import hashlib,json

POLICY='PROVEN_SOURCE_CALL_NEW_V29'
COUNT_POLICY='CALLSITE_TARGET_SOURCE_RELATION_V31'
def sha(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def js_view(rows, entities, file_to_source, receipt):
    assert receipt.get('normalization_completed') and receipt.get('producer_binding')
    ledger=[];observations=[];seen=set()
    for row in rows:
        key=row['id'];site_key=(row['file_id'],key);assert site_key not in seen;seen.add(site_key)
        r=row['declared_target'];targets=[];reason=None
        owner=entities.get(row['caller_id']);source=file_to_source.get(row['file_id'])
        if row['kind'] not in ('CALL','NEW'):reason='NOT_CALL_OR_NEW'
        elif not owner or owner['file_id']!=row['file_id'] or owner['context_id']!=row['context_id']:reason='INVALID_CALLER_CONTEXT'
        elif source is None:reason='SOURCE_SCOPE_EXCLUDED'
        elif r['status']=='RESOLVED_LOCAL' and r.get('target',{}).get('reference_kind')=='LOCAL':
            # A resolved local declaration is definite even with an explicitly incomplete search.
            targets=[r['target']]
        else:
            # Candidate possibility is not definite target evidence. Accept only explicit per-target PROVEN.
            targets=[t for t in r.get('candidates',[]) if t.get('reference_kind')=='LOCAL' and t.get('support')=='PROVEN' and t.get('definite') is True]
            if not targets:reason='RETAIN_'+r['status']
        obs=[]
        for t in targets:
            target=entities.get(t['stable_id'])
            if not target:reason='INVALID_TARGET';continue
            if target['kind'] not in (('CLASS','EXECUTABLE') if row['kind']=='NEW' else ('EXECUTABLE',)):
                reason='WRONG_TARGET_KIND';continue
            dest=file_to_source.get(target['file_id'])
            if dest is None:reason='TARGET_SCOPE_EXCLUDED';continue
            token=(key,t['stable_id'],source,dest)
            observations.append(dict(site_id=key,file_id=row['file_id'],target_id=t['stable_id'],source=source,target=dest,
                caller_id=row['caller_id'],caller_kind=owner['kind'],kind=row['kind'],target_kind=target['kind'],
                resolution_status=r['status'],candidate_completeness=r.get('candidate_completeness'),
                self_pair=source==dest))
            obs.append(list(token))
        ledger.append(dict(raw_site_id=key,raw_pointer=row.get('_pointer'),raw_record_sha256=sha({k:v for k,v in row.items() if k!='_pointer'}),
            disposition='ADMITTED_WITH_PARTIAL_TARGET_UNIVERSE' if obs and r.get('candidate_completeness')!='COMPLETE' else 'ADMITTED' if obs else reason,
            observations=obs))
    return finish(ledger,observations,dict(receipt,source_file_ownership=file_to_source))

def python_view(raw, file_to_source, receipt):
    ledger=[];observations=[]
    for r in raw.bundle['relations']:
        site=r['site'];source=file_to_source.get(site['file_id']);obs=[];reason='NOT_CALLABLE_DECLARATION'
        if r['question']=='CALLABLE_DECLARATION':
            target=r.get('target');reason='RETAIN_'+r['status']
            # The producer contract defines RECOVERED_PARTIAL as one recovered
            # declaration plus an unknown remainder. Keep that declaration as
            # partial static evidence; never promote it to exact runtime dispatch.
            if r['status']=='RECOVERED_PARTIAL' and len(r['candidates'])==1 and r['unknown_remainder'] and r['completeness']=='PARTIAL':
                candidate=r['candidates'][0]
                if candidate['locality']=='LOCAL':target=candidate
            if source and r['status'] in ('RESOLVED_LOCAL','RECOVERED_PARTIAL') and target and r['type_purpose']=='RUNTIME' and r['guard'] in ('UNCONDITIONAL','CONDITIONAL','RUNTIME_BRANCH'):
                t=raw.refs[target['id']];dest=file_to_source.get(t.get('file_id'))
                if dest and t['kind'] in ('EXECUTABLE','TYPE'):
                    key=(site['id'],target['id'],source,dest)
                    observations.append(dict(site_id=site['id'],file_id=site['file_id'],target_id=target['id'],source=source,target=dest,caller_id=site['evaluation_owner_id'],
                        caller_kind=raw.entities[site['evaluation_owner_id']]['kind'],target_kind=t['kind'],kind='CALL',resolution_status=r['status'],
                        candidate_completeness=r['completeness'],unknown_remainder=r['unknown_remainder'],self_pair=source==dest))
                    obs=[list(key)];reason='ADMITTED' if r['completeness']=='COMPLETE_WITHIN_CONTEXT' and not r['unknown_remainder'] else 'ADMITTED_WITH_PARTIAL_TARGET_UNIVERSE'
                else:reason='TARGET_SCOPE_EXCLUDED'
            elif source is None:reason='SOURCE_SCOPE_EXCLUDED'
        ledger.append(dict(raw_site_id=r['id'],callsite_id=site['id'],raw_record_sha256=sha(r),disposition=reason,observations=obs))
    return finish(ledger,observations,dict(receipt,source_file_ownership=file_to_source))

def finish(ledger, observations, receipt):
    """Validate identity before deduplicating target observations or source relations.

    Native site IDs are retained verbatim. The file and producer namespace protect
    local IDs; the producer artifact hash is a conservative snapshot namespace
    when an explicit source snapshot is absent from an older wrapper's receipt.
    No declaration ID participates in the counted source-relation key.
    """
    if not receipt.get('normalization_completed'):
        raise ValueError('NORMALIZATION_NOT_ESTABLISHED')
    binding=receipt.get('producer_binding')
    producer=receipt.get('producer_namespace') or (binding.get('sha256') if isinstance(binding,dict) else None)
    snapshot=receipt.get('source_snapshot_id') or ('producer-artifact:'+producer if producer else None)
    if not snapshot or not producer:
        raise ValueError('MISSING_SNAPSHOT_OR_PRODUCER_IDENTITY')
    ownership=receipt.get('source_file_ownership',{})
    allowed=set(ownership.values())
    if not ownership:raise ValueError('MISSING_SOURCE_FILE_OWNERSHIP')
    sites={};declarations={};callers={};unique={};relations={};supplied=0
    for original in observations:
        supplied+=1;o=dict(original)
        for key in ['site_id','target_id','source','target','caller_id','kind','file_id']:
            if not isinstance(o.get(key),str) or not o[key]:raise ValueError('MISSING_IDENTITY:'+key)
        snap=o.get('source_snapshot_id',snapshot);namespace=o.get('producer_namespace',producer)
        if not isinstance(snap,str) or not snap or not isinstance(namespace,str) or not namespace:
            raise ValueError('INVALID_SNAPSHOT_OR_PRODUCER_IDENTITY')
        if ownership.get(o['file_id'])!=o['source'] or o['target'] not in allowed:
            raise ValueError('INVALID_SOURCE_OWNERSHIP')
        if type(o.get('self_pair')) is not bool or o['self_pair']!=(o['source']==o['target']):
            raise ValueError('CONTRADICTORY_SELF_IDENTITY')
        site=(snap,namespace,o['file_id'],o['site_id'])
        site_owner=(o['source'],o['caller_id'],o['kind'])
        if site in sites and sites[site]!=site_owner:raise ValueError('CONFLICTING_SITE_IDENTITY')
        sites[site]=site_owner
        for table,key,value in [(declarations,(snap,namespace,o['target_id']),o['target']),
                                (callers,(snap,namespace,o['caller_id']),(o['file_id'],o['source']))]:
            if key in table and table[key]!=value:raise ValueError('CONFLICTING_DECLARATION_OWNERSHIP')
            table[key]=value
        observation_key=site+(o['target_id'],o['source'],o['target'])
        if observation_key in unique and unique[observation_key]!=o:
            raise ValueError('CONFLICTING_TARGET_OBSERVATION')
        unique[observation_key]=o
        counted_key=site+(o['source'],o['target'])
        relations.setdefault(counted_key,set()).add(o['target_id'])
    obs=[unique[k] for k in sorted(unique)]
    counts=Counter((key[-2],key[-1]) for key in relations if key[-2]!=key[-1])
    graph=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=[[a,b,n] for (a,b),n in sorted(counts.items())])
    return dict(policy=POLICY,graph=graph,graph_id=sha(graph),raw_records=len(ledger),dispositions=dict(Counter(r['disposition'] for r in ledger)),
        normalized_target_observations=len(obs),self_observations=sum(o['self_pair'] for o in obs),
        ledger=ledger,observations=obs,normalization_receipt=receipt,count_policy_id=COUNT_POLICY,
        supplied_target_observations=supplied,exact_duplicate_observations=supplied-len(obs),
        unique_source_relations=len(relations),unique_cross_source_relations=sum(counts.values()),
        unique_self_relations=sum(k[-2]==k[-1] for k in relations),
        multiple_declaration_groups=sum(len(v)>1 for v in relations.values()),
        multiple_declaration_cross_source_groups=sum(len(v)>1 and k[-2]!=k[-1] for k,v in relations.items()),
        counted_relations=[dict(source_snapshot_id=k[0],producer_namespace=k[1],file_id=k[2],site_id=k[3],source=k[4],target=k[5],target_declaration_ids=sorted(v)) for k,v in sorted(relations.items())],
        completeness='Complete traversal of the bound observed artifact, not complete runtime calls or complete target resolution')
