"""Writer-side physical-source and declared-invocation projections."""
import collections
import json
import posixpath
import numpy as np
from ..core.text import tokenize, build_tfidf, rldec_similarity
from ..core.stopwords import english_stopwords
from .policy import TOKENS, STOPWORD_SHA256, canonical, check, sha, span_bytes, document


def study_exclusions(native, files):
    if native.short != 'obojobo': return {}
    configs = []; names = collections.defaultdict(list)
    for f in files.values():
        if f['path'].endswith('package.json'):
            data = json.loads(native.source(f['id'])); base = posixpath.dirname(f['path'])
            names[data.get('name')].append(base)
            if base and data.get('jest'): configs.append((base, f['path'], data['jest']))
    setup = collections.defaultdict(list)
    for base, path, config in configs:
        for item in config.get('setupFiles', []) + config.get('setupFilesAfterEnv', []):
            if item.startswith('.'): target = posixpath.normpath(posixpath.join(base, item))
            else:
                name, _, suffix = item.partition('/'); roots = names[name]
                check(len(roots) == 1, 'unbound source-configured Jest setup: ' + item)
                target = posixpath.join(roots[0], suffix)
            setup[target].append(path)
    result = {}
    for f in files.values():
        path = f['path']; reasons = []; witnesses = []
        cfg = next((c for c in sorted(configs, key=lambda c: -len(c[0])) if path.startswith(c[0] + '/')), None)
        if cfg:
            if '/__tests__/' in '/' + path: reasons.append('ADAPTER_EXPLICIT_TEST_DIRECTORY_POLICY')
            if '/__mocks__/' in '/' + path: reasons.append('ADAPTER_EXPLICIT_TEST_MOCK_DIRECTORY_POLICY')
            if path.endswith(('.test.js', '.test.jsx')): reasons.append('ADAPTER_EXPLICIT_TEST_SUFFIX_POLICY')
            if reasons: witnesses.append(cfg[1])
        if path in setup: reasons.append('SOURCE_CONFIGURED_JEST_SETUP'); witnesses.extend(setup[path])
        if reasons: result[f['id']] = {'reasons': reasons, 'configuration_witnesses': sorted(set(witnesses))}
    return result


def locus(e, entities):
    chain = []
    while e:
        s = e.get('span', {})
        chain.append([e['kind'], e.get('file_id'), s.get('start_original_byte'), s.get('end_original_byte'), e.get('name_status'), e.get('name')])
        e = entities.get(e.get('owner_id'))
    return chain


def collapse(witnesses):
    contexts = [w['context_id'] for w in witnesses]
    if len(contexts) != len(set(contexts)): return 'SAME_CONTEXT_COLLISION_NO_AGGREGATION', None
    targets = {canonical(w['target_locus']) for w in witnesses if w['target_locus'] is not None}
    if len(targets) > 1: return 'CONFLICTING_DECLARATIONS_NO_AGGREGATION', None
    if not targets: return 'NO_STRONG_DECLARATION', None
    return ('AGREED_STATIC_SUPPORT' if all(w['target_locus'] is not None for w in witnesses) else 'PARTIAL_CONTEXT_STATIC_SUPPORT'), next(w for w in witnesses if w['target_locus'] is not None)


def produce(native):
    files = native.table('source_files'); entities = native.table('entities'); contexts = native.table('contexts')
    details = native.table('executables', 'entity_id'); excluded = study_exclusions(native, files)
    member = collections.defaultdict(set)
    for m in native.rows('memberships'):
        if m['inclusion_state'] == 'INCLUDED' and contexts[m['context_id']]['purpose'] == 'PRODUCTION': member[m['file_id']].add(m['context_id'])
    scope = []; selected = []
    for fid, f in files.items():
        reasons = []
        for field, required in [('ownership','FIRST_PARTY'),('source_set_role','PRODUCTION'),('inclusion_state','INCLUDED'),('acquisition_status','ACQUIRED'),('decode_status','DECODED')]:
            if f[field] != required: reasons.append(field.upper() + '_' + f[field])
        if not member[fid]: reasons.append('NO_INCLUDED_PRODUCTION_MEMBERSHIP')
        reasons.extend(excluded.get(fid, {}).get('reasons', []))
        scope.append({'file_id': fid, 'path': f['path'], 'native_pointer': f['_pointer'], 'native_labels': {k:f[k] for k in ('ownership','source_set_role','inclusion_state','component_role','origin')}, 'reasons': reasons, 'configuration_witnesses': excluded.get(fid, {}).get('configuration_witnesses', []), 'admitted': not reasons})
        if not reasons: selected.append(fid)
    selected.sort(key=lambda fid:(files[fid]['path'].encode(), fid.encode())); admitted = set(selected)
    texts = {fid:native.source(fid) for fid in files}; unit_map = []; docs = []
    for i, fid in enumerate(selected):
        f = files[fid]; alias = 'f%06d' % i
        unit_map.append({'ordinal': i, 'alias': alias, 'kind': 'PHYSICAL_SOURCE', 'file_id': fid, 'path': f['path'], 'native_pointer': f['_pointer'], 'context_ids': sorted(member[fid]), 'original_sha256': f['original_hash'], 'canonical_sha256': sha(texts[fid]), 'original_bytes': f['original_byte_length'], 'canonical_bytes': len(texts[fid]), 'decode': 'STRICT_UTF8_BOM_AWARE'})
        docs.append({'alias':alias,'file_id':fid,'path':f['path'],'original_sha256':f['original_hash'],'canonical_sha256':sha(texts[fid]),'content':texts[fid].decode('utf-8')})
    axes = [r['alias'] for r in unit_map]; offsets = {fid:i for i,fid in enumerate(selected)}
    ops = [e for e in entities.values() if e['kind']=='EXECUTABLE' and e['file_id'] in admitted and e['context_id'] in member[e['file_id']] and e['id'] in details and not details[e['id']].get('implicit',False) and e.get('origin')!='LANGUAGE_IMPLICIT']
    ops.sort(key=lambda e:(files[e['file_id']]['path'].encode(), e['context_id'].encode(), e['span']['start_original_byte'], e['span']['end_original_byte'],e['id'].encode()))
    op_index = {e['id']:i for i,e in enumerate(ops)}; op_docs=[]; nodes=[]; overlaps=collections.defaultdict(list)
    for i,e in enumerate(ops):
        block,separators=document(texts[e['file_id']],e); overlaps[canonical(locus(e,entities))].append(e['id'])
        nodes.append({'ordinal':i,'alias':e['id'],'entity_id':e['id'],'context_id':e['context_id'],'file_id':e['file_id'],'owner_id':e.get('owner_id',''),'native_pointer':e['_pointer']})
        op_docs.append({'entity_id':e['id'],'file_id':e['file_id'],'context_id':e['context_id'],'native_pointer':e['_pointer'],'span':e.get('span'),'source_segments':e.get('source_segments'),'inserted_separators':separators,'sha256':sha(block),'content':block.decode()})
    groups=collections.defaultdict(list); dispositions=[]; occurrences=[]
    adjacency=np.zeros((len(ops),len(ops)),dtype=np.float64)
    for s in native.rows('invocation_sites'):
        r=s['declared_target']; target=None
        if s['file_id'] not in admitted: reason='SOURCE_SCOPE_EXCLUDED'
        elif s['context_id'] not in member[s['file_id']]: reason='CONTEXT_SCOPE_EXCLUDED'
        elif s['kind'] not in ('CALL','NEW','TAGGED_TEMPLATE'): reason='MODULE_CHANNEL_ONLY'
        elif r['status']!='RESOLVED_LOCAL' or r.get('candidate_completeness')!='COMPLETE' or r.get('target',{}).get('reference_kind')!='LOCAL': reason='DECLARATION_'+r['status']
        else:
            t=entities[r['target']['stable_id']]
            if t['kind'] not in (('CLASS','EXECUTABLE') if s['kind']=='NEW' else ('EXECUTABLE',)): reason='WRONG_TARGET_KIND'
            elif t['file_id'] not in admitted: reason='TARGET_SCOPE_EXCLUDED'
            elif t['context_id'] not in member[t['file_id']]: reason='TARGET_CONTEXT_SCOPE_EXCLUDED'
            else: reason='STATIC_DECLARATION_SUPPORTED'; target=t
        w={'id':s['id'],'native_pointer':s['_pointer'],'context_id':s['context_id'],'file_id':s['file_id'],'caller_id':s['caller_id'],'kind':s['kind'],'declared_target':r,'runtime_dispatch':s['runtime_dispatch'],'disposition':reason,'target_id':target['id'] if target else None,'target_file_id':target['file_id'] if target else None,'target_locus':locus(target,entities) if target else None}
        dispositions.append(w)
        if s['file_id'] in admitted and s['context_id'] in member[s['file_id']] and s['kind'] in ('CALL','NEW','TAGGED_TEMPLATE'):
            span=s['span']; signature=[s['file_id'],s['region_id'],s['kind'],span['start_original_byte'],span['end_original_byte'],locus(entities[s['caller_id']],entities),sha(span_bytes(texts[s['file_id']],span)),s.get('source_segments',[])]
            groups[canonical(signature)].append(w)
        if target and s['caller_id'] in op_index and target['id'] in op_index:
            occurrences.append(w); a,b=op_index[s['caller_id']],op_index[target['id']]
            if a!=b: adjacency[a,b]=adjacency[b,a]=1.
    matrix=np.zeros((len(selected),len(selected)),dtype=np.float64); group_rows=[]
    for signature,witnesses in sorted(groups.items()):
        status,w=collapse(witnesses); row={'authored_signature':json.loads(signature),'status':status,'witnesses':witnesses,'contributes':w is not None}
        if w is not None:
            a,b=offsets[w['file_id']],offsets[w['target_file_id']]; matrix[a,b]+=1; row['source_alias']=axes[a]; row['target_alias']=axes[b]
        group_rows.append(row)
    removed=TOKENS|english_stopwords(); counts={d['alias']:collections.Counter(tokenize(d['content'],excluded_tokens=removed)) for d in docs}
    tfidf=build_tfidf(axes,{},token_counts_by_id=counts)
    vocabulary={'terms':list(tfidf.vocabulary),'df':list(tfidf.document_frequencies),'idf':list(tfidf.inverse_document_frequencies),'raw_counts':{k:dict(sorted(v.items())) for k,v in counts.items()},'retained_similarity_columns':[i for i,df in enumerate(tfidf.document_frequencies) if df<=len(axes)//2],'english_stopwords_sha256':STOPWORD_SHA256,'javascript_study_tokens':sorted(TOKENS)}
    observation={'inventory_files':len(files),'physical_documents':len(selected),'study_excluded_files':len(excluded),'native_parse_units':native.validation['counts']['parse_units'],'context_specific_invocations':len(dispositions),'authored_groups':len(group_rows),'accepted_authored_groups':int(matrix.sum()),'directed_nonzero_file_cells':int(np.count_nonzero(matrix)),'cross_file_occurrences':int(matrix.sum()-np.trace(matrix)),'file_matrix_cells':int(matrix.size),'scoped_executables':len(ops),'scoped_executable_occurrences':len(occurrences),'executable_isolates':int(np.count_nonzero(adjacency.sum(axis=1)==0)),'physical_executable_loci':len(overlaps),'overlap_groups':[v for v in overlaps.values() if len(v)>1],'candidate_terminal_pairs':native.validation['counts']['candidate_terminal_pairs'],'tokens':sum(sum(v.values()) for v in counts.values()),'vocabulary':len(tfidf.vocabulary),'invocation_dispositions':dict(collections.Counter(w['disposition'] for w in dispositions)),'authored_group_dispositions':dict(collections.Counter(g['status'] for g in group_rows))}
    return dict(units=unit_map,documents=docs,scope=scope,axes=axes,I=matrix,T=tfidf.matrix,S=rldec_similarity(tfidf),vocabulary=vocabulary,groups=group_rows,dispositions=dispositions,nodes=nodes,method_documents=op_docs,occurrences=occurrences,A=adjacency,observation=observation)
