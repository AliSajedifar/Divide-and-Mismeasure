"""Focused changed-boundary cases; no real old-cohort replay or model execution."""
import json

import numpy as np
import pytest

from m2m_adapters.java_additional5 import intake, package, publication, dcp
from m2m_adapters.petclinic_c0.common import read,write,sha
from m2m_adapters.core.serialization import read_parquet_matrix,write_parquet
from test_petclinic_c0 import fixture


def small_context():
    c=fixture();c.subject='synthetic-additional5';c.selected=dict(subject_id=c.subject,parser_destination_relative='java/parser/synthetic/native',native_mode='FULL');c.receipt={};c.declarations={}
    # Admit all fixture files under the new cohort, including its isolated row.
    for role in c.roles.values():role['file_role']='CARRIER_FILE'
    return c


def test_new_cohort_population_and_retained_call_recipe():
    c=small_context();p,e=package.prepare(c)
    assert len(p['units'])==3
    assert p['C'].tolist()==[[0,1,1],[0,0,0],[0,0,0]]
    assert len(p['op_edges'])==3  # two METHOD_CALLs plus construction, not reference
    assert np.array_equal(p['C'],e['C'])


@pytest.mark.parametrize('corruption',['numeric','axis','document','uncertainty'])
def test_resealed_corrupt_input_is_rejected(tmp_path,corruption):
    c=small_context();p,e=package.prepare(c);root=tmp_path/'package';impl={'identity':'fixture'}
    package.emit(root,'rldec',c,p,impl);package.verify(root,'rldec',c,e,impl)
    if corruption in ('numeric','axis'):
        f=root/'class_interactions.parquet';a,rows,cols=read_parquet_matrix(f)
        if corruption=='numeric':a[0,0]+=1
        else:rows.reverse()
        write_parquet(f,a,rows,cols)
    elif corruption=='document':
        f=root/'source-documents.jsonl';rows=package.lines(f);rows[0]['content']='invented';f.write_text('\n'.join(json.dumps(x) for x in rows),encoding='utf8')
    else:
        f=root/'evidence-dispositions.jsonl';rows=package.lines(f);rows[0]['native_status']['status']='RECOVERED_PARTIAL';f.write_text('\n'.join(json.dumps(x) for x in rows),encoding='utf8')
    m=read(root/'manifest.json');m['members']=package.members(root);write(root/'manifest.json',m)
    with pytest.raises(ValueError):package.verify(root,'rldec',c,e,impl)


def test_publication_detects_changed_payload_and_preserves_conflict(tmp_path):
    src=tmp_path/'source';dst=tmp_path/'destination';src.write_bytes(b'checked');bound=publication.stream_binding(src)
    src.write_bytes(b'changed')
    with pytest.raises(ValueError,match='after verification'):publication.copy_bound(src,dst,bound)
    assert not dst.exists()
    src.write_bytes(b'checked');dst.write_bytes(b'original')
    with pytest.raises(ValueError,match='conflict'):publication.copy_bound(src,dst,bound)
    assert dst.read_bytes()==b'original'


def span(a,b):
    return dict(file_id='file',start_utf8_byte=a,end_utf8_byte=b,start_original_byte=a,end_original_byte=b)


def tparameter_fixture():
    entities={'outer':dict(id='outer',kind='TYPE',file_id='file',span=span(0,100)),
              'inner':dict(id='inner',kind='EXECUTABLE',file_id='file',span=span(20,80))}
    declarations={'t1':dict(id='t1',kind='TYPE_PARAMETER',name='T',declared_type_syntax='T',owner_id='outer',declaration_span=span(2,3)),
                  't2':dict(id='t2',kind='TYPE_PARAMETER',name='T',declared_type_syntax='T',owner_id='inner',declaration_span=span(22,23))}
    relations=[dict(id='r1',source_declaration_id='outer',kind='GENERAL_TYPE_REFERENCE',resolution_status='RESOLVED_LOCAL',resolved_target='t1',span=span(10,11)),
               dict(id='r2',source_declaration_id='inner',kind='RETURN_TYPE',resolution_status='RESOLVED_LOCAL',resolved_target='t2',span=span(30,31))]
    b={'extensions':[dict(namespace=intake.STATIC,payload=dict(source_file_id='file',structural_relations=relations))]}
    files={'file':dict(canonical_utf8_text='T'*100)}
    return b,declarations,entities,files


def test_same_spelling_type_parameters_are_owner_scoped():
    b,d,e,f=tparameter_fixture();assert len(intake.structural(b,d,e,f)[0])==2
    b['extensions'][0]['payload']['structural_relations'][1]['resolved_target']='t1'
    with pytest.raises(ValueError,match='shadowed'):intake.structural(b,d,e,f)


@pytest.mark.parametrize('change',['dangling','kind','owner'])
def test_structural_type_parameter_invalid_targets_fail(change):
    b,d,e,f=tparameter_fixture();r=b['extensions'][0]['payload']['structural_relations'][1]
    if change=='dangling':r['resolved_target']='absent'
    if change=='kind':r['resolved_target']='inner'
    if change=='owner':d['t2']['owner_id']='missing'
    with pytest.raises(ValueError):intake.structural(b,d,e,f)


def annotation_fixture():
    s=span(2,4);a=dict(id='a',target_id='owner',file_id='file',span=s,exact_source_slice='@A',member_values=[])
    row=dict(candidate_key=sha((intake.LAYER+'\nfile\n2:4').encode()),span=s,exact_source_slice='@A',base_view_available=True,
             representations=[dict(view='BASE_RECORD',representation_id='a',target_id='owner',member_path='',value_digest=sha(b'annotation-member-values-v1\nn=0'))])
    p=dict(source_file_id='file',representation_contract=intake.LAYER,representation_coverage=[row],application_values=[],default_values=[],occurrence_terminals=[],assurance=dict(census_occurrences=0,terminal_occurrences=0,**{k:0 for k in ('duplicate_terminals','extra_occurrences','missing_occurrences','kind_mismatches','owner_mismatches','span_mismatches')}))
    return dict(entities=[dict(id='owner',span=span(0,10))],annotation_facts=[a]),dict(payload=p)


@pytest.mark.parametrize('change',['missing','duplicate','wrong_origin','duplicate_mirror'])
def test_annotation_layer_cannot_silently_lose_or_duplicate_candidates(change):
    b,w=annotation_fixture();assert intake.layered(b,w,{}, {})==(1,1)
    if change=='missing':w['payload']['representation_coverage']=[]
    if change=='duplicate':w['payload']['representation_coverage']*=2
    if change=='wrong_origin':w['payload']['representation_coverage'][0]['base_view_available']=False
    if change=='duplicate_mirror':b['annotation_facts']*=2
    with pytest.raises(ValueError):intake.layered(b,w,{}, {})


def test_composite_sql_direction_and_unknown_keys():
    sql='CREATE TABLE parent (a INT, b INT, PRIMARY KEY(a,b)); CREATE TABLE child (x INT, y INT, FOREIGN KEY(x,y) REFERENCES parent(a,b));'
    tables,rels,_=dcp.sql_schema(sql,{'fixture':'hand-derived'})
    assert tables[0]['primary_key']==['a','b']
    assert (rels[0]['source'],rels[0]['source_columns'],rels[0]['target'],rels[0]['target_columns'])==('child',['x','y'],'parent',['a','b'])
    schema=dict(tables=tables,relationships=rels);dcp.validate_schema(schema)
    rels[0]['target_columns']=['missing','b']
    with pytest.raises(ValueError,match='field absent'):dcp.validate_schema(schema)


def test_valid_looking_composite_endpoint_reorder_is_rejected(tmp_path):
    text='CREATE TABLE p (a INT, b INT, PRIMARY KEY(a,b)); CREATE TABLE c (x INT, y INT, FOREIGN KEY(x,y) REFERENCES p(a,b));'
    tables,rels,_=dcp.sql_schema(text,{'fixture':'ordered source'})
    schema=dict(subject='fixture',tables=tables,relationships=rels)
    data,order,relations,owners=dcp.terminals(schema,['unit'])
    for name,v in [('schema.json',schema),('data.json',data),('table-order.json',order),('relationships.json',relations),('file-ownership.json',owners)]:write(tmp_path/name,v)
    assert dcp.verify_terminals(tmp_path,None)['relationships']==1
    relations[0]['target_columns'].reverse();write(tmp_path/'relationships.json',relations)
    with pytest.raises(ValueError,match='ordered directed'):dcp.verify_terminals(tmp_path,None)


def test_unknown_document_key_is_preserved_as_unknown():
    schema=dict(subject='fixture',tables=[dict(name='doc',source_kind='MORPHIA_SOURCE_DOCUMENT',columns=[{'name':'_id'}],primary_key=[],primary_key_state='UNKNOWN',owner_records=[])],relationships=[])
    data,_,_,owners=dcp.terminals(schema,['unit'])
    assert next(iter(data.values()))['primary_key_state']=='UNKNOWN'
    assert next(iter(data.values()))['primary_key']==[]
    assert owners[0]['other_ownership']=='UNKNOWN'
