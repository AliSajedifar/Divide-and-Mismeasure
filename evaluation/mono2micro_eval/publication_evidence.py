"""Read frozen source evidence; never execute a parser or a decomposition model."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sqlite3

from .contracts import require, stable
from .evidence import load


def signature_facts(op, fact, language):
    result = deepcopy(op)
    if result.get('signature_known') is True:
        return result
    sig = fact.get('signature', {})
    require(not sig.get('signature_error'), 'INVALID_RETAINED_SIGNATURE_FACT', op['id'])
    partial = sig.get('explicit_signature') or fact.get('partial_explicit_facts') or op.get('explicit_signature')
    parameters = None
    if language == 'python' and partial:
        names, types = partial.get('parameter_names'), partial.get('parameter_types')
        if isinstance(names, list) and isinstance(types, list):
            require(len(names) == len(types), 'PARAMETER_ARITY_MISMATCH', op['id'])
            parameters = [dict(name=n, type=t) for n,t in zip(names,types)]
        ret = partial.get('return_type')
        returns = [] if ret == 'None' else ([ret] if ret else None)
    elif language == 'js':
        ids, params, types = fact.get('parameter_ids'), fact.get('parameters'), fact.get('explicit_parameter_types')
        if isinstance(ids,list) and isinstance(params,list):
            require([p['id'] for p in params] == ids, 'PARAMETER_IDENTITY_MISMATCH', op['id'])
            require(all(p['owner_id'] == op['id'] for p in params), 'PARAMETER_OWNER_MISMATCH', op['id'])
            if types is None: types = [p.get('declared_type_syntax') for p in params]
            require(len(types) == len(params), 'PARAMETER_ARITY_MISMATCH', op['id'])
            parameters = [dict(name=p.get('name') if p.get('name_status')=='EXPLICIT' else None,type=t) for p,t in zip(params,types)]
        ret = fact.get('explicit_return_type')
        returns = [] if fact['native_kind']=='CONSTRUCTOR' or ret=='void' else ([ret] if ret else None)
    elif language == 'go':
        if isinstance(fact.get('parameters'),list):
            parameters = [dict(name=p.get('name'),type=p.get('type_text') if p.get('type_status')=='KNOWN' else None) for p in fact['parameters']]
        returns = [p.get('type_text') if p.get('type_status')=='KNOWN' else None for p in fact['returns']] if isinstance(fact.get('returns'),list) else None
    else:
        returns = None
    result['signature_evidence'] = dict(parameters=parameters, returns=returns,
        explicit_input_atoms=sig.get('input_atoms') or [], explicit_output_atoms=sig.get('output_atoms') or [])
    return result


def collect_calls(records, population, named, channel):
    """Conserve all observed records and aggregate only real local endpoints."""
    counts = Counter(); old = Counter(); dispositions = Counter(); seen = {}; retained=[]
    for r in records:
        if channel == 'js-conservation':
            key=r['invocation_id'];a=r['caller_id'];b=r.get('target_id');status=r['resolution']['status']
            admitted=status=='RESOLVED_LOCAL'
            if admitted: require(r['resolution'].get('target',{}).get('stable_id')==b,'CONTRADICTORY_CALL_TARGET',key)
        elif channel == 'js':
            key=r['id'];a=r['caller_id'];target=r.get('declared_target',{});status=target.get('status');b=target.get('target',{}).get('stable_id')
            admitted=status=='RESOLVED_LOCAL'
        elif channel == 'go':
            if r['family']!='occurrence' or r['data'].get('kind')!='CALL':continue
            d=r['data'];key=r['id'];a=d.get('owner',{}).get('id');b=d.get('binding',{}).get('target',{}).get('id');status=d.get('binding',{}).get('status')
            admitted=status=='BOUND'
        elif channel == 'python':
            if r.get('question')!='CALLABLE_DECLARATION':continue
            a=r['site']['evaluation_owner_id'];target=r.get('target') or {};b=target.get('id');key=(r['site']['id'],b);status=r['status']
            admitted=status=='RESOLVED_LOCAL' and r['completeness']=='COMPLETE_WITHIN_CONTEXT' and target.get('locality')=='LOCAL' and target.get('address_kind')=='ENTITY'
        identity=(a,b,status,admitted)
        if key in seen:
            require(seen[key]==identity,'CONTRADICTORY_CALL_SITE',str(key))
            dispositions['DUPLICATE_SITE_TARGET']+=1;continue
        seen[key]=identity
        if not admitted: reason='RESOLUTION_'+str(status)
        elif a not in population: reason='CALLER_OUTSIDE_DECLARED_CALLABLE_SCOPE'
        elif b not in population: reason='TARGET_OUTSIDE_DECLARED_CALLABLE_SCOPE'
        else:
            reason='INCLUDED';counts[a,b]+=1;retained.append([key,a,b])
            if a in named and b in named:old[a,b]+=1
        dispositions[reason]+=1
    pairs=lambda c:[[a,b,n] for (a,b),n in sorted(c.items())]
    return pairs(counts),pairs(old),dict(channel=channel,observed_record_count=sum(dispositions.values()),
        distinct_record_count=len(seen),dispositions=dict(dispositions),accepted_occurrences=sum(counts.values()),
        accepted_distinct_pairs=len(counts),accepted_nonself_pairs=sum(a!=b for a,b in counts),
        accepted_site_endpoint_fingerprint=stable(retained),all_record_identity_fingerprint=stable(sorted((str(k),v) for k,v in seen.items())))


def build_project(project, store):
    ev=load(project,store,retain_source=project['language']=='java')
    require(ev['inventory_complete'] and not ev.get('operation_issue') and not ev.get('owner_issue'), 'INVALID_OPERATION_INVENTORY')
    named=set(ev['operations']);language=project['language'];source=store.json(project['evidence'])
    refs=[project['evidence']];facts={};excluded={}
    if language=='java':
        population=named
        require(not ev['graph_issues'], 'INVALID_JAVA_GRAPH')
        pairs=[list(x) for x in ev['graphs']['EXECUTABLE'] if x[0] in population and x[1] in population]
        previous=pairs
        audit=dict(channel='JAVA_DECLARED_TARGET', observed_contract=ev['summary'],
                   accepted_distinct_pairs=len(pairs),accepted_occurrences=sum(x[2] for x in pairs))
        refs += [project['completion']] if project.get('completion') else []
        ev['graphs']['OPERATION']=[tuple(x) for x in previous]
        ev['count_modes']['OPERATION']='CALLSITE_TARGET_ENTITY'
    else:
        provenance=source['source_provenance'];saved=provenance['completed_campaign_v19']
        rawfacts=store.json(saved['signatures']);refs.append(saved['signatures'])
        facts={f['id']:f for f in rawfacts['operations']}
        require(len(facts)==len(rawfacts['operations']), 'DUPLICATE_CALLABLE_FACT')
        population=set()
        allowed={'go':{'FUNCTION','METHOD','INTERFACE_METHOD','CLOSURE'},'python':{'FUNCTION','LAMBDA'},
                 'js':{'METHOD','CONSTRUCTOR','FUNCTION_DECLARATION','FUNCTION_EXPRESSION','ARROW_FUNCTION','GETTER','SETTER'}}[language]
        origins={'go':{'AUTHORED'},'python':{'AVAILABLE'},'js':{'HANDWRITTEN'}}[language]
        for oid,f in sorted(facts.items()):
            if f['native_kind'] not in allowed:excluded[oid]='NON_CALLABLE_CONTAINER';continue
            if f.get('origin') not in origins:excluded[oid]='NOT_AUTHORED_AVAILABLE';continue
            require(oid in ev['units']['EXECUTABLE'] and oid in ev['executable_owners'], 'CALLABLE_ID_OR_OWNER_NOT_ESTABLISHED',oid)
            require(bool(f.get('source_span')) and bool(f.get('source_sha256') or f.get('source_document_sha256')),
                    'CALLABLE_SOURCE_GROUNDING_MISSING',oid)
            population.add(oid)
        require(named<=population, 'NAMED_POPULATION_NOT_PRESERVED')
        for oid in named: ev['operations'][oid]=signature_facts(ev['operations'][oid],facts[oid],language)
        if language=='js':
            callref=saved.get('calls')
            if callref:
                calls=store.json(callref);refs.append(callref)
                require(calls['available'] is True and len(calls['records'])==calls['raw_invocations'], 'CALL_RECORD_CONSERVATION_FAILED')
                pairs,previous,audit=collect_calls(calls['records'],population,named,'js-conservation')
                require(previous==calls['positive_distinct_pairs'],'NAMED_GRAPH_REPLAY_MISMATCH')
                require(pairs==calls['alternate_callable_proposal']['pairs'],'CALLABLE_GRAPH_REPLAY_MISMATCH')
                audit['retained_conservation_replay']=True
            else:
                cache=provenance['batch1']['cache'];dbpath=Path(cache['index_path'])
                require(dbpath.stat().st_size==cache['index_bytes'],'CALL_CACHE_SIZE_CHANGED')
                hashed=hashlib.sha256()
                with sqlite3.connect(dbpath.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
                    def records():
                        for pointer,text in db.execute('SELECT pointer,data FROM records WHERE family=? ORDER BY rowid',('invocation_sites',)):
                            hashed.update((pointer+'\n'+text+'\n').encode());yield json.loads(text)
                    pairs,previous,audit=collect_calls(records(),population,named,'js')
                audit['source_records_sha256']=hashed.hexdigest()
                audit['cache_receipt']=cache
                audit['cache_verification']='Retained receipt and current size; every invocation record read and fingerprinted; full cache not rehashed.'
        else:
            callref=provenance['batch1']['source'];calls=store.json(callref);refs.append(callref)
            pairs,previous,audit=collect_calls(calls['records'] if language=='go' else calls['relations'],population,named,language)
        old=sorted([list(x) for x in ev['graphs']['OPERATION']])
        require(previous==old, 'PREVIOUS_NAMED_GRAPH_REPLAY_MISMATCH',project['subject_id'])
    owners={oid:ev['executable_owners'][oid] for oid in sorted(population)}
    require(all(owner in ev['units'][project['source_unit']] for owner in owners.values()),'INVALID_CALLABLE_SOURCE_OWNER')
    graph=dict(available=True,valid=True,complete=True,count_mode='CALLSITE_TARGET_ENTITY',positive_pairs=sorted(pairs))
    view=dict(subject_id=project['subject_id'],language=language,source_snapshot_id=project['source_snapshot_id'],
        scope_id='source_declared_callable_v1',population_ids=sorted(population),owners=owners,graph=graph,
        named_population_ids=sorted(named),excluded_ids=excluded,
        grounding_fingerprint=stable({o:facts[o] for o in sorted(population)}) if facts else stable(sorted(named)),
        sources=refs,audit=audit,old_graph_fingerprint=stable(sorted(previous)),
        old_population_fingerprint=stable(sorted(named)),added_callable_ids=sorted(population-named),
        added_pairs=[p for p in pairs if p[0] not in named or p[1] not in named])
    view['population_fingerprint']=stable(view['population_ids'])
    view['graph_fingerprint']=stable(graph)
    view['evidence_view_fingerprint']=stable(view)
    return ev,view
