"""Bound r2/r3 and layered-annotation receiving, without executing the producer.

Layer lineage is a Python transcription of the supplied, hash-bound
AnnotationRepresentationJsonValidator and ADR0038. It is an Adapter receiving
specification, not a replacement producer schema or an independent Java census.
"""
from __future__ import annotations

import base64
import collections
import hashlib
import json
import re
from types import SimpleNamespace

import jsonschema

from ..petclinic_c0.common import binding, canonical, keyed, read, require, sha, span_pair, write
from ..petclinic_c0.intake import validate_common
from ..core.r10_occurrences import composed_schema, _application_count, _value_count, _flat_target, identity

R3_HASH = '008d24b2f123491d204650e24f507c296b2f72b4c40b17e8ce2edc39c80a5757'
R2_HASH = 'b00144bd88afe8b7951862f64b37e71570b15685df21e14e02873c1870ba84ed'
LAYER = 'java-layered-annotation-representation-v1'
STATIC = 'org.mono2micro.java.staticsemantics'
ANNOTATION = 'org.mono2micro.java.annotationoccurrences'


def contained(outer, inner):
    return bool(outer and inner and outer['file_id'] == inner['file_id'] and
                outer['start_utf8_byte'] <= inner['start_utf8_byte'] <= inner['end_utf8_byte'] <= outer['end_utf8_byte'])


def part(value):
    return 'null;' if value is None else 'v='+str(len(str(value).encode('utf-8')))+':'+str(value)


def framed_list(values):
    return 'n='+str(len(values))+''.join('|'+str(i)+'='+str(len(v.encode()))+':'+v for i, v in enumerate(values))


def normalized(value):
    kind = value['kind']
    if kind == 'LITERAL':
        return part(kind)+part(value['literal_kind'])+part(value['canonical_value'])
    if kind == 'ARRAY':
        return part(kind)+framed_list([normalized(v) for v in value['elements']])
    if kind == 'NESTED_ANNOTATION':
        return part(kind)+member_values(value['member_values'])
    if kind == 'ENUM_CONSTANT':
        return part(kind)+part(value['constant_name'])
    if kind == 'CLASS_LITERAL':
        return part(kind)
    if kind == 'CONSTANT':
        return part(kind)+normalized(value['value'])
    raise ValueError('Unsupported normalized annotation value kind: '+kind)


def member_values(values):
    return framed_list([''.join(part(v.get(k)) for k in ('member_name', 'value_kind', 'origin', 'raw_expression'))+
                        normalized(v['normalized_value']) for v in values])


def at(values, path, default=False):
    m = re.match(r'[\w$]+', path)
    require(m, 'annotation member path syntax')
    found = [v for v in values if (default and m[0] == 'default') or m[0] == v['member_name']]
    require(len(found) == 1, 'annotation member path absent/ambiguous')
    value = found[0]['normalized_value']; tail = path[m.end():]
    while tail:
        if tail.startswith('['):
            m = re.match(r'\[(\d+)\]', tail)
            require(m and value['kind'] == 'ARRAY', 'annotation array path')
            index = int(m[1]); require(index < len(value['elements']), 'annotation array index')
            value = value['elements'][index]; tail = tail[m.end():]
        elif tail.startswith('.') and value['kind'] == 'NESTED_ANNOTATION':
            return at(value['member_values'], tail[1:])
        else:
            raise ValueError('annotation recursive member path')
    return value


def layered(bundle, wrapper, declarations, static_annotations):
    """Reconstruct every required coverage row, never counting mirrors twice."""
    p = wrapper['payload']; fid = p['source_file_id']
    require(p['representation_contract'] == LAYER, 'annotation representation version')
    spans = {e['id']: e.get('span') for e in bundle['entities']}
    for d in declarations.values():
        spans[d['id']] = spans.get(d.get('owner_id')) if d['kind'] == 'LOCAL' else d.get('declaration_span')
    rows = {}; roots = []

    def add(span, text, view, rid, target, path, values):
        require(isinstance(span, dict) and isinstance(text, str), 'annotation representation source absent')
        key = sha((LAYER+'\n'+fid+'\n'+str(span['start_utf8_byte'])+':'+str(span['end_utf8_byte'])).encode())
        row = rows.setdefault(key, dict(candidate_key=key, span=span, exact_source_slice=text, base_view_available=False, representations=[]))
        require(row['span'] == span and row['exact_source_slice'] == text, 'annotation candidate mirror source drift')
        row['base_view_available'] |= view == 'BASE_RECORD'
        ref = dict(view=view, representation_id=rid, target_id=target, member_path=path,
                   value_digest=sha(('annotation-member-values-v1\n'+member_values(values)).encode()))
        require(ref not in row['representations'], 'duplicate annotation representation path')
        row['representations'].append(ref)
        if view != 'NESTED_VALUE':
            require(contained(spans.get(target), span), 'annotation target does not contain application')

    for fact in bundle['annotation_facts']:
        if fact['file_id'] == fid:
            roots.append((fact['id'], fact['target_id'], fact['span'], fact['member_values'], False))
            add(fact['span'], fact['exact_source_slice'], 'BASE_RECORD', fact['id'], fact['target_id'], '', fact['member_values'])
    applications = keyed(p['application_values'])
    require(collections.Counter(a['annotation_target_fact_id'] for a in applications.values()) ==
            collections.Counter(aid for aid, a in static_annotations.items() if a['span']['file_id'] == fid),
            'each static annotation needs exactly one typed application')
    for fact in applications.values():
        d = declarations[fact['target_id']]; original = static_annotations[fact['annotation_target_fact_id']]
        require(d['kind'] == fact['target_kind'], 'typed annotation declaration kind')
        for key in ('target_id', 'target_kind', 'annotation_type', 'span', 'exact_source_slice'):
            require(original[key] == fact[key], 'typed annotation/static mirror '+key)
        resolution = fact['type_resolution']; status = resolution['status']
        converted = {'RESOLVED_PROJECT_EXCLUDED': 'PROJECT_EXCLUDED', 'RECOVERED_PARTIAL': 'RECOVERED'}.get(status, status)
        require(original['resolution_status'] == converted, 'typed annotation status mirror')
        roots.append((fact['id'], fact['target_id'], fact['span'], fact['member_values'], False))
        add(fact['span'], fact['exact_source_slice'], 'TYPED_APPLICATION', fact['id'], fact['target_id'], '', fact['member_values'])
    for fact in p['default_values']:
        require(fact['declaration_id'] in spans, 'annotation default declaration absent')
        roots.append((fact['id'], fact['declaration_id'], fact['declaration_span'], [fact['value']], True))
    terminals = p['occurrence_terminals']
    require(len({canonical(t) for t in terminals}) == len(terminals), 'duplicate annotation occurrence terminal')
    for t in terminals:
        require(t['target_id'] in spans, 'annotation occurrence target absent')
        if t['exact_kind'] != 'NESTED_ANNOTATION':
            continue
        path = t['owner_suffix']; require(path.startswith('|'), 'nested annotation path absent')
        candidates = []
        for root in roots:
            if root[1] == t['target_id'] and contained(root[2], t['span']):
                try:
                    value = at(root[3], path[1:], root[4])
                    if value['kind'] == 'NESTED_ANNOTATION': candidates.append((root, value))
                except (ValueError, KeyError, IndexError):
                    pass
        require(len(candidates) == 1, 'nested annotation representation absent/ambiguous')
        root, nested = candidates[0]
        for member in nested['member_values']:
            if member['origin'] == 'EXPLICIT':
                children = [c for c in terminals if c['target_id'] == t['target_id'] and
                            c['owner_suffix'] == path+'.'+member['member_name'] and c['family'] == 'annotation.value' and contained(t['span'], c['span'])]
                require(len(children) == 1 and children[0]['exact_source_slice'] == member['raw_expression'], 'nested member order/source')
        add(t['span'], t['exact_source_slice'], 'NESTED_VALUE', root[0], root[1], path, nested['member_values'])
    expected = []
    for key in sorted(rows):
        row = rows[key]; row['representations'].sort(key=lambda v: v['view']+v['representation_id']+v['target_id']+v['member_path'])
        expected.append(row)
    require(expected == p['representation_coverage'], 'annotation source-to-representation coverage does not close')
    assurance = p['assurance']
    require(assurance['census_occurrences'] == assurance['terminal_occurrences'] and all(assurance[k] == 0 for k in
            ('duplicate_terminals', 'extra_occurrences', 'missing_occurrences', 'kind_mismatches', 'owner_mismatches', 'span_mismatches')), 'native annotation assurance closure')
    count = sum(_application_count(a['member_values']) for a in bundle['annotation_facts'] if a['file_id'] == fid)
    count += sum(_application_count(a['member_values']) for a in applications.values())
    count += sum(1+_value_count(a['value']['normalized_value']) for a in p['default_values'])
    require(count == len(terminals), 'annotation recursive occurrence count/order closure')
    return len(expected), sum(len(r['representations']) for r in expected)


def annotation_semantics(c, transport):
    """Retained nested-schema/RI rules plus the additive 1.1 lineage checks.

    This separately recorded receiving pass permits reuse of the already decoded
    immutable operation context when the new nested-rule implementation changes.
    """
    root = transport/'schemas'/c.selected['producer_commit']
    base = read(root/'parser-schema/src/main/resources/META-INF/mono2micro/schema/2.1/bundle.schema.json')
    av = jsonschema.Draft202012Validator(composed_schema(base, read(root/'docs/research/java-annotation-occurrence-extension-v1.schema.json')))
    diagnostics = {d['diagnostic_id'] for d in c.bundle['diagnostics']}
    static = {a['id']: a for e in c.bundle['extensions'] if e['namespace'] == STATIC for a in e['payload']['annotation_targets']}

    def reference(ref, kind):
        if ref is None: return
        if ref['reference_kind'] == 'LOCAL':
            e = c.entities.get(ref['stable_id'])
            require(e and (kind is None or e['kind'] == kind) and e['inclusion_state'] == 'INCLUDED', 'annotation reference kind/scope')
        elif ref['reference_kind'] == 'EXTERNAL':
            require(ref['external_id'] not in c.entities and (ref['origin'] == 'java.base' or re.fullmatch(r'.+@sha256:[0-9a-f]{64}', ref['origin'])) and not ref['origin'].startswith('jdt-source-binding'), 'annotation external origin')
        elif ref['reference_kind'] == 'CANDIDATES':
            for child in ref['values']: reference(child,kind)

    def resolution(r, kind):
        reference(r.get('target'),kind)
        for key in ('declaring_type_reference','receiver_type_reference'): reference(r.get(key),'TYPE')
        for child in r['candidates']: reference(child,kind)
        require(set(r['diagnostic_ids']) <= diagnostics,'annotation diagnostic reference')

    def norm(n):
        for key,kind in [('enum_type','TYPE'),('type_reference','TYPE'),('annotation_type','TYPE'),('constant_reference','FIELD')]:
            if key in n: reference(n[key],kind)
        if n['kind']=='ARRAY':
            for x in n['elements']: norm(x)
        if n['kind']=='NESTED_ANNOTATION':
            for x in n['member_values']: member(x)
        if n['kind']=='CONSTANT':norm(n['value'])

    def member(v):
        n=v['normalized_value'];resolution(v['resolution'],{'CONSTANT':'FIELD','CLASS_LITERAL':'TYPE','NESTED_ANNOTATION':'TYPE'}.get(n['kind']));norm(n)
        target=v['resolution'].get('target');wanted=next((n[k] for k in ('type_reference','constant_reference','annotation_type','enum_type') if k in n),None)
        if target and wanted:
            equal=target==wanted
            if n['kind']=='ENUM_CONSTANT' and not equal:
                if target['reference_kind']==wanted['reference_kind']=='LOCAL':
                    e=c.entities.get(target['stable_id'],{});equal=e.get('kind')=='FIELD' and e.get('owner_id')==wanted['stable_id'] and e.get('name')==n['constant_name']
                elif target['reference_kind']==wanted['reference_kind'] and target['reference_kind'] in ('EXTERNAL','PROJECT_EXCLUDED'):
                    key='origin' if target['reference_kind']=='EXTERNAL' else 'scope_root_id'
                    equal=target.get(key)==wanted.get(key) and target.get('descriptor')==wanted.get('descriptor','')+'.'+n['constant_name']
            require(equal,'annotation normalized/resolution target mismatch')
    for a in c.bundle['annotation_facts']:
        resolution(a['annotation_type'],'TYPE')
        for v in a['member_values']:member(v)
    total=0
    for e in c.bundle['extensions']:
        if e['namespace']!=ANNOTATION:continue
        p=e['payload'];av.validate({k:v for k,v in p.items() if k not in ('representation_contract','representation_coverage')})
        require(e['provenance']=='INDEPENDENT_JDT_SOURCE_OCCURRENCE_ASSURANCE','annotation wrapper provenance')
        require(e['id']==identity({'analysis':p['base_analysis_id'],'file':p['source_file_id'],'schema':p['schema_version']})[0],'annotation wrapper identity')
        for a in p['application_values']:
            resolution(a['type_resolution'],'TYPE')
            target=a['type_resolution'].get('target');candidates=a['type_resolution']['candidates']
            wanted=_flat_target(target) if target else '|'.join(sorted(_flat_target(x) or '' for x in candidates)) if candidates else None
            require(static[a['annotation_target_fact_id']].get('resolved_target')==wanted,'annotation static target mirror')
            require((a['id'],a['semantic_key'])==identity({'annotation-target-fact':a['annotation_target_fact_id'],'extension':p['schema_version']}),'annotation application identity')
            for v in a['member_values']:member(v)
        for a in p['default_values']:member(a['value'])
        if e['version']=='1.1.0':total+=layered(c.bundle,e,c.declarations,static)[0]
    return dict(status='PASS_NESTED_ANNOTATION_SCHEMA_REFERENCE_AND_LAYERED_SEMANTICS',source_candidates=total,contract_sources='Supplied exact Java validators; existing composed_schema/identity/count rules retained')


def structural(bundle, declarations, entities, files):
    """Extension-only type variables never become base TYPEs or erased targets."""
    tparams = {k: d for k, d in declarations.items() if d['kind'] == 'TYPE_PARAMETER'}
    for d in tparams.values():
        owner = entities.get(d.get('owner_id'))
        require(owner and owner['kind'] in {'TYPE', 'EXECUTABLE'}, 'type parameter owner kind')
        require(not d.get('base_entity_id') and contained(owner.get('span'), d.get('declaration_span')), 'type parameter owner/file/span')
        require(d['name'] == d['declared_type_syntax'].split()[0], 'type parameter authored name')
    relation_ids = set(); counts = collections.Counter()
    for extension in bundle['extensions']:
        if extension['namespace'] != STATIC: continue
        fid = extension['payload']['source_file_id']
        for r in extension['payload']['structural_relations']:
            require(r['id'] not in relation_ids, 'duplicate structural occurrence'); relation_ids.add(r['id'])
            require(r['source_declaration_id'] in declarations or r['source_declaration_id'] in entities, 'structural source absent')
            counts[r['resolution_status']] += 1
            if r['resolution_status'] != 'RESOLVED_LOCAL': continue
            target = r['resolved_target']
            if target in tparams:
                require(r['kind'] in {'FIELD_TYPE', 'PARAMETER_TYPE', 'RETURN_TYPE', 'GENERAL_TYPE_REFERENCE'}, 'type parameter structural position')
                d = tparams[target]; owner = entities[d['owner_id']]
                require(fid == owner['file_id'] and contained(owner['span'], r['span']), 'type parameter lexical containment')
                raw = files[fid]['canonical_utf8_text'].encode()[r['span']['start_utf8_byte']:r['span']['end_utf8_byte']].decode()
                require(raw == d['name'], 'type parameter reference spelling')
                for other in tparams.values():
                    if other['id'] == target or other['name'] != d['name']: continue
                    other_owner = entities[other['owner_id']]
                    require(not (contained(owner['span'], other_owner['span']) and owner['span'] != other_owner['span'] and contained(other_owner['span'], r['span'])), 'type parameter shadowed target')
            else:
                wanted_kind = 'EXECUTABLE' if r['kind'] == 'REFERENCES_EXECUTABLE' else 'TYPE'
                require(target in entities and entities[target]['kind'] == wanted_kind, 'structural target absent or wrong kind')
    return tparams, dict(counts)


def context(request, selected, work):
    transport = request/'source-handoff'; root = transport/'subjects'/selected['subject_id']/'native'
    # Native member exactness is independent of historical absolute runtime paths.
    inventory = {'SHA256SUMS'}
    for line in (root/'SHA256SUMS').read_text('utf-8').splitlines():
        digest, name = line.split(maxsplit=1); name = name.lstrip('*'); inventory.add(name)
        require((root/name).resolve().is_relative_to(root.resolve()), 'unsafe native member')
        require(binding(root/name)['sha256'] == digest, 'native byte mismatch: '+name)
    require(inventory == {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}, 'native membership mismatch')
    package = read(root/'analysis-package.json')
    require(package['checkpoint'] == 'VALIDATED_ANALYSIS_PACKAGE' and package['overall_status'] == 'PASS', 'native checkpoint')
    for key, expected in [('subject_commit', selected['subject_commit']), ('subject_git_tree', selected['subject_tree']), ('canonical_bundle_sha256', selected['selected_canonical']['sha256'])]:
        require(package[key] == expected, 'native package binding '+key)
    require(binding(root/'authority.yaml')['sha256'] == package['authority_file_sha256'], 'native authority bytes')
    require(read(root/'validation/analysis-validation.json')['overall_status'] == 'PASS', 'historical native validation receipt')
    raw = (root/'run-1/canonical-bundle.json').read_bytes()
    require(sha(raw) == selected['selected_canonical']['sha256'] and len(raw) == selected['selected_canonical']['bytes'], 'selected canonical')
    b = json.loads(raw); del raw
    require(b['analysis']['schema_version'] == '2.1' and b['analysis']['identity_version'] == 'm2m-id-v1', 'base schema/identity')
    require(b['analysis']['achieved_mode'] == selected['native_mode'], 'native mode preserved')
    schema_root = transport/'schemas'/selected['producer_commit']
    base = schema_root/'parser-schema/src/main/resources/META-INF/mono2micro/schema/2.1/bundle.schema.json'
    require(binding(base)['sha256'] == '00e1d75fcb1d4a9b90d382203aa81f82de18d4eee45b7862564d327e5ddb363a', 'base schema pin')
    jsonschema.Draft202012Validator(read(base)).validate(b)
    files, entities = validate_common(b, 'java')
    manifest = read(root/'intake/subject-content-manifest.json'); source_entries = {e['path']: e for e in manifest['entries']}
    require(manifest['commit'] == selected['subject_commit'] and manifest['gitTree'] == selected['subject_tree'], 'source revision/tree')
    chunks = {}
    for f in files.values():
        raw = base64.b64decode(f['original_content_base64'], validate=True)
        entry = source_entries[f['path']]
        require(sha(raw) == f['original_hash'] == entry['sha256'] and len(raw) == entry['byteLength'], 'source-byte custody')
        require(hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest() == entry['gitObjectId'], 'source Git blob binding')
        require(raw.decode('utf-8-sig') == f['canonical_utf8_text'], 'source decoding')
        chunks[f['id']] = [dict(start=0, end=len(raw), bytes=raw)]
    static_path = schema_root/'docs/research/java-static-semantics-extension-v1-schema-r2.json'
    wanted_hash = R2_HASH
    if selected['static_schema_revision'] == 'r3':
        static_path = transport/'schemas/sha256'/R3_HASH/'java-static-semantics-extension-v1-schema-r3.json'; wanted_hash = R3_HASH
    require(selected['static_schema_revision'] in ('r2', 'r3') and binding(static_path)['sha256'] == wanted_hash, 'bound static schema dispatch')
    sv = jsonschema.Draft202012Validator(read(static_path))
    legacy = read(schema_root/'docs/research/java-annotation-occurrence-extension-v1.schema.json')
    av = jsonschema.Draft202012Validator(legacy)
    seen = set(); declarations = {}; annotations = {}
    for ext in b['extensions']:
        p = ext['payload']; fid = p['source_file_id']; ns = ext['namespace']
        require(ns in (STATIC, ANNOTATION) and ext['subjects'] == [fid] and fid in files and p['base_analysis_id'] == b['analysis']['analysis_id'], 'extension binding')
        require((ns, fid) not in seen, 'duplicate extension'); seen.add((ns, fid))
        require(ext['required_semantics'], 'required extension semantics flag')
        if ns == STATIC:
            require(ext['version'] == '1.0.0', 'static wrapper version'); sv.validate(p)
            for d in p['declarations']:
                require(d['id'] not in declarations, 'duplicate extension declaration'); declarations[d['id']] = d
            for a in p['annotation_targets']:
                require(a['id'] not in annotations, 'duplicate static annotation'); annotations[a['id']] = a
        else:
            require(ext['version'] in ('1.0.0', '1.1.0'), 'annotation wrapper version')
            if ext['version'] == '1.1.0':
                require(set(p) == set(legacy['properties']) | {'representation_contract', 'representation_coverage'}, 'annotation 1.1 exact field contract')
                require(isinstance(p['representation_coverage'], list), 'annotation required representation coverage')
                # The strict legacy portion remains validated; additive fields are
                # checked by the exact reconstruction below, never ignored.
                av.validate({k: v for k, v in p.items() if k not in ('representation_contract', 'representation_coverage')})
            else:
                av.validate(p)
    require(seen == {(ns, fid) for ns in (STATIC, ANNOTATION) for fid in files}, 'per-file extension closure')
    for d in declarations.values():
        if d.get('owner_id'): require(d['owner_id'] in entities or d['owner_id'] in declarations, 'extension owner absent')
        if d.get('base_entity_id'): require(d['base_entity_id'] in entities, 'extension base entity absent')
    tparams, statuses = structural(b, declarations, entities, files)
    candidates = mirrors = 0
    for ext in b['extensions']:
        if ext['namespace'] == ANNOTATION and ext['version'] == '1.1.0':
            n, m = layered(b, ext, declarations, annotations); candidates += n; mirrors += m

    def source_and_refs(value):
        if isinstance(value, list):
            for row in value: source_and_refs(row)
        elif isinstance(value, dict):
            if value.get('reference_kind') == 'LOCAL':
                require(value['stable_id'] in entities, 'base local reference cannot target extension declaration')
            if value.get('semantic_key') and value.get('id'):
                require(value['id'].split(':')[-1] == sha(('identity-scheme=m2m-id-v1\n'+value['semantic_key']).encode()), 'native stable identity')
            for span_name, text_name in [('span', 'exact_source_slice'), ('declaration_span', 'exact_declaration_slice'), ('member_name_span', 'exact_member_name'), ('value_span', 'exact_value_slice')]:
                span = value.get(span_name)
                if span and text_name in value:
                    require(span['file_id'] in files, 'source span file')
                    a, z = span_pair(span); raw = chunks[span['file_id']][0]['bytes']
                    require(0 <= a <= z <= len(raw) and raw[a:z].decode('utf-8') == value[text_name], 'native reversible source coordinates')
            for v in value.values(): source_and_refs(v)
    # Source bodies are strings and are not parsed or executed.
    source_and_refs(b)
    implicit = [e for e in b['executables'] if e.get('origin') == 'LANGUAGE_IMPLICIT']
    for e in implicit:
        require(e['implicit'] and not e.get('body_span') and not e.get('declaration_span'), 'implicit constructor has authored body/span')
    receipt = dict(status='PASS_BOUNDED_ADDITIONAL5_RECEIVING', subject=selected['subject_id'], selected_run=1,
                   native_mode=b['analysis']['achieved_mode'], static_schema=dict(revision=selected['static_schema_revision'], **binding(static_path)),
                   annotation_spec='ADAPTER_TRANSCRIPTION_ADR0038_JSON_VALIDATOR_V1', annotation_source_candidates=candidates,
                   annotation_representations=mirrors, type_parameters=list(tparams.values()), structural_statuses=statuses,
                   source_files=len(files), native_types=len(b['java_types']), native_executables=len(b['executables']),
                   implicit_executables=len(implicit), invocations=len(b['invocation_sites']), native_files=len(inventory),
                   diagnostics=dict(collections.Counter(d.get('code', d.get('kind', 'UNKNOWN')) for d in b['diagnostics'])),
                   claim='Receiving/schema/source/reference checks, not independent Parser extraction or runtime completeness')
    result = SimpleNamespace(language='java', subject=selected['subject_id'], selected=selected, root=root, bundle=b, files=files,
                           entities=entities, declarations=declarations, chunks=chunks,
                           roles={f['path']: {'file_role': 'CARRIER_FILE'} for f in files.values()}, receipt=receipt)
    receipt['annotation_semantics'] = annotation_semantics(result, request/'source-handoff')
    write(work/'checks'/f"{selected['subject_id']}-intake.json", receipt)
    return result
