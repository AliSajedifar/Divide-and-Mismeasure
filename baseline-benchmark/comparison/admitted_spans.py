"""Identifier evidence restricted to the exact declared physical byte segments."""
import base64
import hashlib
from collections import defaultdict
from adapter.coordinates import captured, Coordinates
from adapter.lexical import Helper, aggregate, count_identifiers
from adapter.reduce import entity
from evaluation.final_vendor.contracts import require


def selected_source_tokens(language, store, axis, config):
    """Scan original code with the existing helper, then admit only bound spans.

    Filtering original byte coordinates avoids feeding holes/synthetic text to
    the tokenizer and prevents context-only regions from supplying features.
    Go already supplies native identifier occurrences and needs no helper.
    """
    files={r['id']:({'id':r['id'],**r['data']} if language=='go' else r)
           for r in store.rows('file' if language=='go' else 'source_files')}
    native={} if language=='go' else store.index('entities')
    helper=None;units=[];witnesses=[];observations={};imports=defaultdict(list)
    if language=='go':
        occ=list(store.rows('occurrence'))
        for r in occ:
            d=r['data']
            if d['kind']=='IMPORT':imports[d['file']['id']].append((d['span']['start'],d['span']['end']))
        for r in occ:
            d=r['data'];fid=d.get('file',{}).get('id')
            if d['kind']!='IDENTIFIER' or d.get('role')=='PACKAGE':continue
            a,z=d['span']['start'],d['span']['end']
            if any(i<=a and z<=j for i,j in imports[fid]):continue
            observations.setdefault(fid,dict(state='complete',diagnostics=[],identifiers=[]))['identifiers'].append(
                dict(start=a,end=z,decoded_name=d['source_text'],spelling=d['source_text'],native_occurrence_id=r['id']))
    else:helper=Helper(language,config)
    try:
        for row in sorted(axis,key=lambda r:r['id']):
            fid=row['file_id'];f=files[fid];raw=captured(f,language)
            require(f['path']==row['path'],'C0_NATIVE_PATH')
            for segment in row['segments']:
                require(hashlib.sha256(raw[segment['start']:segment['end']]).hexdigest()==segment['sha256'],'C0_ADMITTED_SEGMENT_HASH')
            n=f if language in ('javascript','go') else native[row['id']]
            require(n['id']==row['id'] and (language in ('javascript','go') or n['file_id']==fid),'C0_NATIVE_ID_OWNER')
            if fid not in observations:
                if language=='python':response=helper.request(file_id=fid,bytes_base64=base64.b64encode(raw).decode('ascii'))
                elif language=='java':
                    roots=store.index('source_roots');builds=store.index('build_units');build=builds[roots[f['source_root_id']]['build_unit_id']]
                    response=helper.request(file_id=fid,text=f['canonical_utf8_text'],syntax_profile=dict(compiler_level=str(build['compiler_level']),compiler_options=build.get('compiler_options',{})))
                elif language=='javascript':
                    profiles={r['data']['id']:r['data'] for r in store.rows('syntax_profiles')}
                    units_for_file=[r['data'] for r in store.rows('parse_units') if r['data'].get('file_id')==fid]
                    chosen={u['syntax_profile_id'] for u in units_for_file}
                    require(len(chosen)==1,'C0_JS_PROFILE_NOT_UNIQUE',str(chosen))
                    profile=profiles[next(iter(chosen))]
                    response=helper.request(file_id=fid,text=f['canonical_utf8_text'],syntax_profile=profile)
                else:response=dict(state='complete' if f.get('parse_status')=='OK' else 'unavailable',diagnostics=[],identifiers=[])
                observations[fid]=response
            response=observations[fid];tokens=[];seen=set()
            coords=Coordinates(f['canonical_utf8_text'],raw,f['encoding']) if language in ('java','javascript') else None
            for t in response['identifiers']:
                a,z=(coords.u16_to_original[t['start']],coords.u16_to_original[t['end']]) if coords else (t['start'],t['end'])
                if (a,z) in seen:continue
                seen.add((a,z))
                if any(s['start']<=a and z<=s['end'] for s in row['segments']):
                    require(raw[a:z].decode(f.get('encoding','utf-8')).lstrip('\ufeff')==t['spelling'],'C0_TOKEN_BYTE_COORDINATE')
                    tokens.append(t)
            lex=aggregate([response['state']],count_identifiers(tokens,language),response['diagnostics'])
            if language=='go' and f.get('parse_status')!='OK':lex=aggregate(['partial' if tokens else 'unavailable'],count_identifiers(tokens,language),['native_parse_'+str(f.get('parse_status'))])
            u=entity(n,f,row['kind'],lex);u['admitted_source_view_identity']=row['source_view_identity'];units.append(u)
            witnesses.append(dict(entity_id=u['id'],file_id=fid,path=f['path'],source_sha256=hashlib.sha256(raw).hexdigest(),
                original_byte_length=len(raw),segments=row['segments'],token_count=len(tokens),lexical=lex,
                first_tokens=tokens[:3],helper_state=response['state'],native_role=u['native_role'],native_owner=row['native_owner']))
    finally:
        if helper:helper.close()
    return units,witnesses
