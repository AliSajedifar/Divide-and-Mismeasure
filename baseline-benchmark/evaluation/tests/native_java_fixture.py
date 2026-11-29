"""Authored Java 2.1 records with embedded static r2/r3 and annotation metadata."""
import hashlib
import json
import zipfile
from tests.fixtures import source, helper_config
from evaluation.legacy5_native import STATIC, ANNOTATION, prepare

TEXT = 'class Port { <T> T send(Class<T> kind) { send(kind); return null; } }'


def span(start, end):
    return dict(file_id='file', start_original_byte=start, end_original_byte=end,
                start_utf8_byte=start, end_utf8_byte=end)


def token(text, offset=0):
    start = TEXT.index(text, offset)
    return span(start, start + len(text))


def write_fixture(root):
    archive = root/'native.zip'
    contexts, selections = [], []
    with zipfile.ZipFile(archive, 'x') as z:
        def put(path, obj):
            raw = json.dumps(obj).encode('utf-8')
            z.writestr(path, raw)
            return dict(path=path, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())

        base = put('base.json', {'version': '2.1'})
        for revision in ('r2', 'r3'):
            selected_mode = 'DEGRADED' if revision == 'r3' else 'FULL'
            meta = dict(analysis_id=revision, schema_version='2.1', achieved_mode=selected_mode)
            captured = dict(source('file', 'Port.java', TEXT, 'java'), source_root_id='root')
            file_span, method_span = span(0,len(TEXT)), span(13,TEXT.index('}')+1)
            cls = dict(id='port', kind='TYPE', inclusion_state='INCLUDED', file_id='file', span=file_span)
            method = dict(id='send', kind='EXECUTABLE', file_id='file', owner_id='port', span=method_span)
            executable = dict(entity_id='send', executable_kind='METHOD', owner_type_id='port', implicit=False,
                              origin='HANDWRITTEN', declaration_span=method_span, body_span=span(TEXT.index('{',12),method_span['end_original_byte']),
                              source_parameter_types=['Class<T>'], varargs=False)
            detail = dict(id='detail', kind='EXECUTABLE_DETAIL', base_entity_id='send', owner_id='port',
                          implicit=False, exact_name_slice='send', name_span=token('send'), return_type_syntax='T')
            param = dict(id='param', kind='PARAMETER', owner_id='send', implicit=False, declared_type_syntax='Class<T>',
                         declaration_span=token('Class<T> kind'), name_span=token('kind'))
            tparam = dict(id='tparam', owner_id='send', kind='TYPE_PARAMETER', source_file_id='file', name_span=token('T'))
            header = dict(schema_version='java-static-semantics-extension-v1', base_analysis_id=revision, source_file_id='file')
            ext = dict(id='static', namespace=STATIC, version='1.0.0', payload=dict(header, declarations=[detail,param,tparam]))
            ann = dict(id='annotations', namespace=ANNOTATION, version='1.1.0',
                       payload=dict(header, schema_version='annotation', representation_contract='annotation'))
            local = dict(status='RESOLVED_LOCAL', target=dict(reference_kind='LOCAL', stable_id='send'))
            site = dict(id='site', kind='METHOD_CALL', file_id='file', caller_id='send', span=token('send(kind)'), declared_target=local)
            relation = dict(id='r', kind='INVOKES_DECLARED', source_id='send', target_reference=local['target'], declared_target=local)
            relation['site_id' if revision=='r2' else 'invocation_site_id']='site'
            unknown = dict(site, id='unknown', declared_target=dict(status='UNRESOLVED'))
            raw = dict(analysis=meta, source_files=[captured], entities=[cls,method], java_types=[dict(entity_id='port', declaration_kind='CLASS')],
                       source_roots=[dict(id='root',build_unit_id='build')],build_units=[dict(id='build',compiler_level='21',compiler_options={})],
                       executables=[executable],invocation_sites=[site,unknown],relations=[relation,dict(relation,id='duplicate-site')],
                       extensions=[ext,ann])
            primary = dict(role='PRIMARY_DATASET',canonical=put(revision+'/canonical.json',raw),
                           execution_manifest=put(revision+'/execution.json',dict(analysis_id=revision)))
            schema = put(revision+'/schema.json',{'$id':'fixture/schema-'+revision})
            shared = dict(subject_id=revision, subject_commit='fixture-source', producer_commit='fixture-producer',
                          native_mode=selected_mode, transport_native_root=revision)
            contexts.append(dict(shared, analysis_id=revision,runs=[primary],base_schema=base,quality='fixture', limitations=['declared local calls only']))
            selections.append(dict(shared,source_file_count=1,candidate_type_count_from_current_reader_predicate=1,
                                   primary_run=primary,extensions=[dict(namespace=STATIC,schema_revision=revision,schema_contract=schema)],
                                   subject_tree='fixture-tree',repository_key='example:port',runtime_set_sha256='fixture-runtime',display_name='Port'))
        put('HANDOFF_INDEX.json',dict(subjects=contexts))
        put('PATH_RELOCATION_MAP.json',{})
    selected = root/'selection.json'
    selected.write_text(json.dumps(dict(subjects=selections,native_input_zip_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())))
    config=root/'config.json'
    config.write_text(json.dumps(helper_config()))
    prepare(archive,selected,config,root/'work')
