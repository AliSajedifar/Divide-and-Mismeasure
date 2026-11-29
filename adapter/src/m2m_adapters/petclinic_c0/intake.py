"""Exact, additive single-subject contexts; never relabel a producer package."""
from __future__ import annotations

import collections
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import jsonschema

from .common import COMMIT, DISTRIBUTION, authenticate, binding, canonical, copy_file, keyed, read, require, sha, slice_segments, span_pair, unbase, write


def copy_tree(source, target, ledger):
    for path in sorted(Path(source).rglob('*')):
        if path.is_file():
            copy_file(path, Path(target) / path.relative_to(source), ledger)


def stage(work, inputs, go_root):
    """Authenticate producer bindings before creating actual independent copies."""
    brief = work / 'brief'
    # The owner-selected brief's checksum table binds its policy and evidence bytes.
    for line in (brief / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        name = name.lstrip('*')
        p = (brief / name).resolve()
        require(p.is_relative_to(brief.resolve()), 'unsafe brief member')
        authenticate(p, {'sha256': digest})
    b = read(brief / '02_INPUT_BINDINGS_AND_SCOPE.json')
    require(b['original_commit'] == COMMIT and b['distribution'] == DISTRIBUTION, 'wrong cohort binding')
    ledger = []
    java = brief / 'evidence/java/native-package'
    native_names = {p.relative_to(java).as_posix() for p in java.rglob('*') if p.is_file()}
    expected_names = {'SHA256SUMS'}
    for line in (java / 'SHA256SUMS').read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        name = name.lstrip('*')
        require((java / name).resolve().is_relative_to(java.resolve()), 'unsafe native member')
        expected_names.add(name)
        authenticate(java / name, {'sha256': digest})
    require(native_names == expected_names, 'Java native member set')
    copy_tree(java, inputs / 'java/parser/petclinic-c0/native-package', ledger)
    for p in (brief / 'evidence/java').rglob('*'):
        if p.is_file() and not p.is_relative_to(java):
            copy_file(p, inputs / 'java/parser/petclinic-c0/_handoff' / p.relative_to(brief / 'evidence/java'), ledger)
    js = b['languages']['js']
    source, target = Path(js['native_source_root']), inputs / 'js/parser/petclinic-c0'
    copy_file(source / 'package/package-index.json', target / 'package/package-index.json', ledger, js['index'])
    for row in js['artifacts'].values():
        copy_file(source / 'package' / row['path'], target / 'package' / row['path'], ledger, row)
    actual_members = {p.relative_to(source / 'package').as_posix() for p in (source / 'package').rglob('*') if p.is_file()}
    require(actual_members == {'package-index.json'} | {r['path'] for r in js['artifacts'].values()}, 'JS exact eight-role package membership')
    copy_file(source / 'publication-receipt.json', target / 'publication-receipt.json', ledger, js['receipt'])
    copy_tree(brief / 'evidence/js', target / '_handoff', ledger)
    scope = read(brief / 'evidence/js/SCOPE_VERSION_RUN_EN.json')['scope']
    copy_file(Path(scope['path']), target / '_handoff/bound-scope.json', ledger, scope)
    request = read(brief / 'evidence/js/PRODUCER_BINDINGS_EN.json')['request']
    copy_file(Path(request['path']), target / '_handoff/prepared-request.json', ledger, request)
    py = b['languages']['python']['transfer_receipt']
    archive = Path(py['archive']['path'])
    authenticate(archive, py['archive'])
    with zipfile.ZipFile(archive) as z:
        require(set(z.namelist()) == {r['member'] for r in py['members']}, 'Python transfer membership')
        for r in py['members']:
            data = z.read(r['member'])
            require(len(data) == r['byte_length'] and sha(data) == r['sha256'], 'Python member identity')
            p = inputs / 'python/parser/petclinic-c0' / r['member']
            require(p.resolve().is_relative_to((inputs / 'python/parser/petclinic-c0').resolve()), 'unsafe transfer member')
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists():
                require(p.read_bytes() == data, 'Python immutable conflict')
            else:
                p.write_bytes(data)
            require(p.read_bytes() == data, 'Python copy readback')
            ledger.append({'source': str(archive)+'!/'+r['member'], 'destination': str(p), 'bytes': len(data), 'sha256': sha(data), 'readback': 'PASS'})
    handoff = go_root / 'handoff/cross-language/petclinic-go'
    go = read(handoff / 'PETCLINIC_GO_OUTPUTS.json') if (handoff / 'PETCLINIC_GO_OUTPUTS.json').exists() else None
    discovery = {'search': ['GoParser/handoff', 'GoParser/results', 'GoParser/PETCLINIC_GO_NATIVE_DATA_HANDOFF.zip'], 'selection': None, 'method': 'Exact named metadata only; no mtime selection or payload sweep'}
    if go:
        require(go['subject']['git_commit'] == COMMIT and go['subject']['distribution_label'] == DISTRIBUTION, 'Go lineage mismatch')
        with zipfile.ZipFile(go_root / 'PETCLINIC_GO_NATIVE_DATA_HANDOFF.zip') as z:
            require(z.read('PETCLINIC_GO_OUTPUTS.json') == (handoff / 'PETCLINIC_GO_OUTPUTS.json').read_bytes(), 'conflicting Go pointers')
        target = inputs / 'go/parser/petclinic-c0'
        for row in go['files']:
            copy_file(row['path'], target / 'native' / row['filename'], ledger, row)
        require({p.name for p in Path(go['native_directory']).iterdir()} == {r['filename'] for r in go['files']}, 'Go native member set')
        copy_tree(handoff, target / '_handoff', ledger)
        for name, row in {'scope': go['source_boundary']['scope_receipt'], 'operational-scope': go['source_boundary']['operational_scope'], **go['receipts']}.items():
            copy_file(row['path'], target / '_handoff' / (name+'.json'), ledger, row)
        discovery['selection'] = {'path': str(handoff / 'PETCLINIC_GO_OUTPUTS.json'), **binding(handoff / 'PETCLINIC_GO_OUTPUTS.json'), 'native_directory': go['native_directory'], 'context_id': go['context_id']}
    write(work / 'source-copy-ledger.json', ledger)
    write(work / 'go-discovery.json', discovery)
    return b


def validate_common(bundle, language):
    """Schema plus consumed joins, kinds and source slices, without a new resolver."""
    files = keyed(bundle['source_files'])
    entities = keyed(bundle['entities'])
    details = keyed(bundle['executables'], 'entity_id')
    for e in entities.values():
        require(e['file_id'] in files, 'entity file join')
        if language == 'java' and e.get('owner_id'):
            require(e['owner_id'] in entities, 'Java entity owner join')
        if e['kind'] == 'EXECUTABLE':
            require(e['id'] in details, 'executable detail join')
    for row in details.values():
        require(row['entity_id'] in entities and entities[row['entity_id']]['kind'] == 'EXECUTABLE', 'executable kind')
    for family in ('invocation_sites', 'relations', 'lexical_facts', 'comment_facts', 'annotation_facts'):
        keyed(bundle[family])
    for site in bundle['invocation_sites']:
        require(site['caller_id'] in entities, 'invocation caller join')
        if language == 'java':
            require(entities[site['caller_id']]['kind'] == 'EXECUTABLE', 'Java caller kind')
        resolution = site['declared_target']
        if resolution.get('status') == 'RESOLVED_LOCAL':
            target = resolution['target']
            require(target['reference_kind'] == 'LOCAL' and target['stable_id'] in entities, 'declared target join')
            permitted = {'EXECUTABLE'} if language == 'java' else {'EXECUTABLE', 'CLASS', 'BINDING', 'PROPERTY'}
            require(entities[target['stable_id']]['kind'] in permitted, 'declared target kind')
    return files, entities


def decode_js_file(f, prepared):
    """Authored bytes only; never use compact offsets as original coordinates."""
    require(prepared['original_sha256'] == f['original_hash'] and prepared['original_byte_length'] == f['original_byte_length'], 'JS original/view identity')
    if 'source_view' in f:
        require(f['source_view'] == prepared, 'JS changed per-view descriptor')
    else:
        require(prepared['mode'] == 'WHOLE', 'JS whole-file view mode')
    original = None
    if 'original_content_base64' in f:
        original = unbase(f['original_content_base64'])
        require(sha(original) == f['original_hash'] and len(original) == f['original_byte_length'], 'JS full original hash')
    else:
        require(f['acquisition_status'] == 'VIEW_ACQUIRED', 'JS missing original condition')
    parts = []; last_end = 0; utf16 = 0
    for chunk in prepared['chunks']:
        raw = unbase(chunk['content_base64'])
        a, b = chunk['original_start'], chunk['original_end']
        require(last_end <= a < b <= f['original_byte_length'], 'JS ordered original chunks')
        require(sha(raw) == chunk['sha256'] and len(raw) == chunk['byte_length'] == b-a, 'JS admitted chunk identity')
        length16 = len(raw.decode('utf-8').encode('utf-16-le'))//2
        require(chunk['admitted_start_utf16'] == utf16 and chunk['admitted_end_utf16'] == utf16+length16, 'JS compact UTF16 map')
        if original is not None:
            require(original[a:b] == raw, 'JS original/chunk mismatch')
        utf16 += length16; last_end = b
        parts.append({'start': a, 'end': b, 'bytes': raw})
    require(sha(b''.join(c['bytes'] for c in parts)) == prepared['admitted_sha256'], 'JS admitted digest')
    return parts


def context(language, inputs, work, reader_python=None):
    root = inputs / language / 'parser/petclinic-c0'
    if language == 'java':
        bundle = read(root / 'native-package/run-1/canonical-bundle.json')
        require(bundle['analysis']['schema_version'] == '2.1', 'Java schema version')
        jsonschema.Draft202012Validator(read(root / '_handoff/schemas/bundle.schema.json')).validate(bundle)
        raw = (root / 'native-package/run-1/canonical-bundle.json').read_bytes()
        require(sha(raw[1549455:2903062]) == '441abce3df038faa91f86c0943e5028eb618508d88e374b11d20e7849b081c60', 'embedded original extension bytes')
        require(json.loads(raw[1549455:2903062]) == bundle['extensions'], 'embedded extension pointer')
        files, entities = validate_common(bundle, language)
        seen = set()
        for e in bundle['extensions']:
            name = {'org.mono2micro.java.annotationoccurrences': 'java-annotation-occurrence-extension-v1.schema.json', 'org.mono2micro.java.staticsemantics': 'java-static-semantics-extension-v1-schema-r2.json'}[e['namespace']]
            jsonschema.Draft202012Validator(read(root / '_handoff/schemas' / name)).validate(e['payload'])
            fid = e['payload']['source_file_id']
            require(e['subjects'] == [fid] and fid in files and e['payload']['base_analysis_id'] == bundle['analysis']['analysis_id'], 'Java extension subjects')
            require((e['namespace'], fid) not in seen, 'duplicate extension subject')
            seen.add((e['namespace'], fid))
        require(seen == {(ns, fid) for ns in ('org.mono2micro.java.annotationoccurrences', 'org.mono2micro.java.staticsemantics') for fid in files}, 'Java per-file extension coverage')
        declarations = dict(entities)
        for extension in bundle['extensions']:
            if extension['namespace'].endswith('staticsemantics'):
                declarations.update(keyed(extension['payload']['declarations']))
        for extension in bundle['extensions']:
            if extension['namespace'].endswith('staticsemantics'):
                for row in extension['payload']['structural_relations']:
                    require(row['source_declaration_id'] in declarations, 'Java structural source join')
                    if row['resolution_status'] == 'RESOLVED_LOCAL':
                        require(row['resolved_target'] in declarations, 'Java structural target join')
        roles = {r['relative_path']: r for r in read(root / '_handoff/provenance/scope-lock.json')['admitted']}
        chunks = {}
        for f in files.values():
            raw = unbase(f['original_content_base64'])
            require(sha(raw) == f['original_hash'] == roles[f['path']]['sha256'], 'Java source identity/role')
            require(raw.decode('utf-8-sig') == f['canonical_utf8_text'], 'Java source encoding')
            chunks[f['id']] = [{'start': 0, 'end': len(raw), 'bytes': raw}]
        for e in entities.values():
            if 'span' in e:
                parts = slice_segments(chunks[e['file_id']], e['span'])
                a, b = span_pair(e['span'])
                require(sum(len(c['bytes']) for c in parts) == b-a, 'Java source coordinate')
        receipt = {'schema': 'PASS', 'embedded_extensions': len(seen), 'source_hashes': 'PASS', 'joins_and_kinds': 'PASS', 'repeatability_run_2': 'PRESERVED_NOT_TRANSFORMED'}
    elif language == 'js':
        bundle = read(root / 'package/semantic/bundle.json')
        require(bundle['analysis']['schema_version'] == 'javascript-bundle-source-view-1', 'JS version')
        jsonschema.Draft202012Validator(read(root / '_handoff/contracts/javascript-bundle-source-view-1.schema.json')).validate(bundle)
        files, entities = validate_common(bundle, language)
        roles = {r['relative_path']: r for r in read(root / '_handoff/bound-scope.json')['files']}
        chunks = {}
        request = read(root / '_handoff/prepared-request.json')
        require(request['revision'] == COMMIT, 'JS revision')
        request_views = {v['selection']['path']: v for v in request['prepared_views']}
        for f in files.values():
            require(f['original_hash'] == roles[f['path']]['sha256'], 'JS role/source join')
            chunks[f['id']] = decode_js_file(f, request_views[f['path']])
        for e in entities.values():
            if e.get('span'):
                for s in e.get('source_segments', [e['span']]):
                    a, b = span_pair(s)
                    pieces = slice_segments(chunks[e['file_id']], s)
                    require(sum(len(c['bytes']) for c in pieces) == b-a, 'JS authored entity outside view')
        # Exact producer view descriptors bind original/compact axes and closure policy.
        for f in files.values():
            if 'source_view' in f:
                require(f['source_view'] == request_views[f['path']], 'JS per-view descriptor binding')
            else:
                require(request_views[f['path']]['mode'] == 'WHOLE', 'JS whole-file view mode')
        receipt = {'schema': 'PASS', 'admitted_chunks': 'PASS', 'prepared_views': 'EXACT', 'missing_original_hash': 'TRUSTED_SELECTOR_ONLY', 'synthetic_text': 'NEVER_USED', 'joins_and_kinds': 'PASS'}
    elif language == 'python':
        require(reader_python is not None, 'Python intake requires the authenticated reader interpreter')
        interpreter = Path(reader_python).resolve(strict=True)
        output = work / 'checks/python049-reader.json'
        command = [str(interpreter), '-I', '-B', str(Path(__file__).with_name('reader049.py')), str(root), str(output)]
        result = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=180)
        write(work / 'checks/python049-command.json', {'command': command, 'returncode': result.returncode, 'stdout': result.stdout, 'stderr': result.stderr})
        require(result.returncode == 0, 'Python049 reader: ' + result.stderr[-2000:])
        receipt = read(output)
        bundle = read(root / 'subjects/petclinic-python/semantic-bundle.json')
        require(sha(canonical(bundle['analysis']['interpretation']['source_view'])) == '024724224dbfdd932cf3bf06d2971ae90e75258e3d3fa7de0cc3dbb87f2d73e1', 'Python view digest')
        files, entities = keyed(bundle['source_files']), keyed(bundle['entities'])
        roles = {r['relative_path']: r for r in read(root / 'RELEASE_INDEX_EN.json')['scope_rows']}
        segments = {r['id']: r['segments'] for r in receipt['segments']}
        chunks = {}
        for f in files.values():
            raw = unbase(f['bytes_base64'])
            require(sha(raw) == f['sha256'] == roles[f['path']]['sha256'], 'Python source binding')
            chunks[f['id']] = [{'start': a, 'end': b, 'bytes': raw[a:b]} for a, b in segments[f['id']]]
    else:
        from ..go_adapter.intake import RawIndex
        # Reuse native mechanical identity, reference-kind, source and inventory audit.
        import uuid
        db = work / ('go-intake-'+uuid.uuid4().hex+'.sqlite')
        raw_index = RawIndex(root / 'native', db)
        receipt = raw_index.universe
        bundle = read(root / 'native/native.json')
        raw_index.close()
        require(bundle['contract_version'] == 'go-native-v1' and bundle['identity_version'] == 'go-id-v1', 'Go native version')
        files = {r['id']: {'id': r['id'], **r['data']} for r in bundle['records'] if r['family'] == 'file'}
        entities = {r['id']: {'id': r['id'], 'file_id': r['data']['file']['id'], 'owner_id': r['data'].get('owner', {}).get('id'), **r['data']} for r in bundle['records'] if r['family'] == 'declaration'}
        roles = {r['relative_path']: r for r in read(root / '_handoff/PETCLINIC_GO_OUTPUTS.json')['source_boundary']['admitted_entries']}
        chunks = {}
        for f in files.values():
            if f['parse_status'] == 'OK':
                raw = unbase(f['content_base64'])
                require(sha(raw) == f['sha256'] == roles[f['path']]['sha256'], 'Go source role binding')
                chunks[f['id']] = [{'start': 0, 'end': len(raw), 'bytes': raw}]
    require(all(f['path'] in roles for f in files.values()), 'missing bound file role')
    receipt = {'language': language, 'status': 'PASS_BOUNDED_NATIVE_INTAKE', 'checks': receipt,
               'native_populations': {k: len(v) for k, v in bundle.items() if isinstance(v, list)},
               'roles': dict(collections.Counter(roles[f['path']]['file_role'] for f in files.values()))}
    write(work / 'checks' / (language+'-intake.json'), receipt)
    return SimpleNamespace(language=language, root=root, bundle=bundle, files=files, entities=entities, roles=roles, chunks=chunks, receipt=receipt)
