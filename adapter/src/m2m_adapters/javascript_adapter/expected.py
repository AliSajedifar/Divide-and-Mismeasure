"""Independent verifier projection. Does not import writer projection or state."""
import collections
import json
import posixpath
import numpy as np
from .expected_boundaries import numeric_tokens
from ..core.stopwords import stopword_bytes
from .policy import TOKENS, STOPWORD_SHA256, canonical, check, sha, span_bytes


def reconstruct(native):
    inventory=list(native.rows('source_files')); contexts={r['id']:r['purpose'] for r in native.rows('contexts')}
    memberships=list(native.rows('memberships')); files={r['id']:r for r in inventory}
    full={r['id']:native.source(r['id']) for r in inventory}; active={}
    for f in inventory:
        active[f['id']]=sorted({m['context_id'] for m in memberships if m['file_id']==f['id'] and m['inclusion_state']=='INCLUDED' and contexts[m['context_id']]=='PRODUCTION'})
    configurations={}; package_names=collections.defaultdict(list); setups=collections.defaultdict(set)
    if native.short=='obojobo':
        for f in inventory:
            if f['path'].endswith('package.json'):
                obj=json.loads(full[f['id']]); directory=posixpath.dirname(f['path']); package_names[obj.get('name')].append(directory)
                if directory and obj.get('jest'): configurations[directory]=(f['path'],obj['jest'])
        for directory,(path,conf) in configurations.items():
            for key in ['setupFilesAfterEnv','setupFiles']:
                for value in conf.get(key,[]):
                    if value[0]=='.': resolved=posixpath.normpath(directory+'/'+value)
                    else:
                        name,_,rest=value.partition('/'); check(len(package_names[name])==1,'verifier ambiguous setup package'); resolved=posixpath.join(package_names[name][0],rest)
                    setups[resolved].add(path)
    scope=[]; kept=[]; study_count=0
    for f in inventory:
        reasons=[]; witnesses=set(); path=f['path']; specific=[]
        candidates=[p for p in configurations if path.startswith(p+'/')]
        if candidates:
            closest=max(candidates,key=len)
            for yes,label in [('/__tests__/' in '/'+path,'ADAPTER_EXPLICIT_TEST_DIRECTORY_POLICY'),('/__mocks__/' in '/'+path,'ADAPTER_EXPLICIT_TEST_MOCK_DIRECTORY_POLICY'),(path.endswith(('.test.js','.test.jsx')),'ADAPTER_EXPLICIT_TEST_SUFFIX_POLICY')]:
                if yes: specific.append(label)
            if specific: witnesses.add(configurations[closest][0])
        if path in setups: specific.append('SOURCE_CONFIGURED_JEST_SETUP'); witnesses.update(setups[path])
        study_count+=bool(specific)
        for key,value in zip(['ownership','source_set_role','inclusion_state','acquisition_status','decode_status'],['FIRST_PARTY','PRODUCTION','INCLUDED','ACQUIRED','DECODED']):
            if f[key]!=value: reasons.append(key.upper()+'_'+f[key])
        if len(active[f['id']])==0: reasons.append('NO_INCLUDED_PRODUCTION_MEMBERSHIP')
        reasons+=specific
        scope.append(dict(file_id=f['id'],path=path,native_pointer=f['_pointer'],native_labels={k:f[k] for k in ['ownership','source_set_role','inclusion_state','component_role','origin']},reasons=reasons,configuration_witnesses=sorted(witnesses),admitted=len(reasons)==0))
        if not reasons: kept.append(f)
    kept=sorted(kept,key=lambda f:(f['path'].encode('utf8'),f['id'].encode('utf8')))
    positions={f['id']:i for i,f in enumerate(kept)}; axes=['f'+str(i).zfill(6) for i in range(len(kept))]; units=[]; docs=[]
    for i,f in enumerate(kept):
        data=full[f['id']]; digest=sha(data)
        units.append(dict(ordinal=i,alias=axes[i],kind='PHYSICAL_SOURCE',file_id=f['id'],path=f['path'],native_pointer=f['_pointer'],context_ids=active[f['id']],original_sha256=f['original_hash'],canonical_sha256=digest,original_bytes=f['original_byte_length'],canonical_bytes=len(data),decode='STRICT_UTF8_BOM_AWARE'))
        docs.append(dict(alias=axes[i],file_id=f['id'],path=f['path'],original_sha256=f['original_hash'],canonical_sha256=digest,content=data.decode('utf8')))
    entities={r['id']:r for r in native.rows('entities')}; detail={r['entity_id']:r for r in native.rows('executables')}
    def owner_chain(identifier):
        result=[]
        while identifier is not None:
            entity=entities[identifier]; anchor=entity.get('span',{})
            result.append([entity['kind'],entity.get('file_id'),anchor.get('start_original_byte'),anchor.get('end_original_byte'),entity.get('name_status'),entity.get('name')]); identifier=entity.get('owner_id')
        return result
    operations=[]
    for entity in entities.values():
        if entity['kind']!='EXECUTABLE' or entity['file_id'] not in positions: continue
        if entity['context_id'] not in active[entity['file_id']] or entity['id'] not in detail: continue
        if detail[entity['id']].get('implicit',False) or entity.get('origin')=='LANGUAGE_IMPLICIT': continue
        operations.append(entity)
    operations.sort(key=lambda e:(files[e['file_id']]['path'].encode(),e['context_id'].encode(),e['span']['start_original_byte'],e['span']['end_original_byte'],e['id'].encode()))
    op_positions={r['id']:i for i,r in enumerate(operations)}; nodes=[]; documents=[]; overlap=collections.defaultdict(list)
    for i,e in enumerate(operations):
        source=full[e['file_id']]; parts=e.get('source_segments'); separators=[]
        if parts is None: content=span_bytes(source,e['span'])
        else:
            chunks=[]
            for part in parts:
                if part.get('kind','SOURCE')=='SOURCE': chunks.append(span_bytes(source,part.get('source_span',part)))
            content=b'\n'.join(chunks); separators=[{'after_segment':j,'utf8':'\n'} for j in range(len(chunks)-1)]
        documents.append(dict(entity_id=e['id'],file_id=e['file_id'],context_id=e['context_id'],native_pointer=e['_pointer'],span=e.get('span'),source_segments=e.get('source_segments'),inserted_separators=separators,sha256=sha(content),content=content.decode('utf8')))
        nodes.append(dict(ordinal=i,alias=e['id'],entity_id=e['id'],context_id=e['context_id'],file_id=e['file_id'],owner_id=e.get('owner_id',''),native_pointer=e['_pointer']))
        overlap[canonical(owner_chain(e['id']))].append(e['id'])
    records=[]; grouped=collections.defaultdict(list); occurrences=[]; A=np.zeros((len(nodes),len(nodes)),dtype='float64')
    for site in native.rows('invocation_sites'):
        binding=site['declared_target']; endpoint=None; reason='DECLARATION_'+binding['status']
        if site['file_id'] not in positions: reason='SOURCE_SCOPE_EXCLUDED'
        elif site['context_id'] not in active[site['file_id']]: reason='CONTEXT_SCOPE_EXCLUDED'
        elif site['kind'] not in ['CALL','NEW','TAGGED_TEMPLATE']: reason='MODULE_CHANNEL_ONLY'
        elif binding['status']=='RESOLVED_LOCAL' and binding.get('candidate_completeness')=='COMPLETE' and binding.get('target',{}).get('reference_kind')=='LOCAL':
            candidate=entities[binding['target']['stable_id']]
            if candidate['kind']!='EXECUTABLE' and not(site['kind']=='NEW' and candidate['kind']=='CLASS'): reason='WRONG_TARGET_KIND'
            elif candidate['file_id'] not in positions: reason='TARGET_SCOPE_EXCLUDED'
            elif candidate['context_id'] not in active[candidate['file_id']]: reason='TARGET_CONTEXT_SCOPE_EXCLUDED'
            else: endpoint=candidate; reason='STATIC_DECLARATION_SUPPORTED'
        witness=dict(id=site['id'],native_pointer=site['_pointer'],context_id=site['context_id'],file_id=site['file_id'],caller_id=site['caller_id'],kind=site['kind'],declared_target=binding,runtime_dispatch=site['runtime_dispatch'],disposition=reason,target_id=endpoint['id'] if endpoint else None,target_file_id=endpoint['file_id'] if endpoint else None,target_locus=owner_chain(endpoint['id']) if endpoint else None)
        records.append(witness)
        if site['file_id'] in positions and site['context_id'] in active[site['file_id']] and site['kind'] in ['CALL','NEW','TAGGED_TEMPLATE']:
            s=site['span']; key=[site['file_id'],site['region_id'],site['kind'],s['start_original_byte'],s['end_original_byte'],owner_chain(site['caller_id']),sha(span_bytes(full[site['file_id']],s)),site.get('source_segments',[])]
            grouped[canonical(key)].append(witness)
        if endpoint and site['caller_id'] in op_positions and endpoint['id'] in op_positions:
            occurrences.append(witness); left=op_positions[site['caller_id']]; right=op_positions[endpoint['id']]
            if left!=right: A[left,right]=1; A[right,left]=1
    I=np.zeros((len(kept),len(kept)),dtype='float64'); groups=[]
    for key in sorted(grouped):
        evidence=grouped[key]; target_loci=[canonical(w['target_locus']) for w in evidence if w['target_locus'] is not None]; frequencies=collections.Counter(w['context_id'] for w in evidence)
        valid=False
        if max(frequencies.values())>1: status='SAME_CONTEXT_COLLISION_NO_AGGREGATION'
        elif len(set(target_loci))>1: status='CONFLICTING_DECLARATIONS_NO_AGGREGATION'
        elif len(target_loci)==0: status='NO_STRONG_DECLARATION'
        else: valid=True; status='AGREED_STATIC_SUPPORT' if len(target_loci)==len(evidence) else 'PARTIAL_CONTEXT_STATIC_SUPPORT'
        entry=dict(authored_signature=json.loads(key),status=status,witnesses=evidence,contributes=valid)
        if valid:
            supporting=[w for w in evidence if w['target_locus'] is not None][0]; i=positions[supporting['file_id']]; j=positions[supporting['target_file_id']]; I[i,j]+=1
            entry.update(source_alias=axes[i],target_alias=axes[j])
        groups.append(entry)
    removed=TOKENS|set(stopword_bytes().decode('utf-8').splitlines())
    counters=[collections.Counter(numeric_tokens(d['content'],excluded_tokens=removed)) for d in docs]
    terms=sorted(set().union(*(set(c) for c in counters)),key=lambda x:x.encode()); df=[sum(t in c for c in counters) for t in terms]
    idf=np.log((1.+len(kept))/(1.+np.array(df,dtype='float64')))+1.
    T=np.zeros((len(kept),len(terms)),dtype='float64')
    for i,c in enumerate(counters):
        T[i]=[c[t]*idf[j] for j,t in enumerate(terms)]; norm=np.sqrt(np.sum(T[i]*T[i]))
        if norm!=0: T[i]/=norm
    retained=[i for i,d in enumerate(df) if d<=len(kept)//2]; filtered=T[:,retained]; S=filtered@filtered.T
    vocab=dict(terms=terms,df=df,idf=idf.tolist(),raw_counts={a:dict(sorted(c.items())) for a,c in zip(axes,counters)},retained_similarity_columns=retained,english_stopwords_sha256=STOPWORD_SHA256,javascript_study_tokens=sorted(TOKENS))
    observation=dict(inventory_files=len(inventory),physical_documents=len(kept),study_excluded_files=study_count,native_parse_units=sum(1 for _ in native.rows('parse_units')),context_specific_invocations=len(records),authored_groups=len(groups),accepted_authored_groups=int(I.sum()),directed_nonzero_file_cells=int(np.count_nonzero(I)),cross_file_occurrences=int(I.sum()-np.trace(I)),file_matrix_cells=int(I.size),scoped_executables=len(nodes),scoped_executable_occurrences=len(occurrences),executable_isolates=int(np.count_nonzero(A.sum(axis=1)==0)),physical_executable_loci=len(overlap),overlap_groups=[v for v in overlap.values() if len(v)>1],candidate_terminal_pairs=native.db.execute("SELECT count(*) FROM records WHERE family IN ('native_candidate_universe','inventory_candidates')").fetchone()[0],tokens=sum(sum(c.values()) for c in counters),vocabulary=len(terms),invocation_dispositions=dict(collections.Counter(w['disposition'] for w in records)),authored_group_dispositions=dict(collections.Counter(g['status'] for g in groups)))
    return dict(units=units,documents=docs,scope=scope,axes=axes,I=I,T=T,S=S,vocabulary=vocab,groups=groups,dispositions=records,nodes=nodes,method_documents=documents,occurrences=occurrences,A=A,observation=observation)
