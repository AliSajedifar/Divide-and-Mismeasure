"""Operation readback on source strings and native records authored for these tests."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from adapter.stream import Store
from common.io import read_json, write_json
from evaluation.prepare_native import prepare
from evaluation.readers import javascript_operations
from tests.fixtures import source


class OperationReadback(unittest.TestCase):
    def test_go_package_known_empty_formals(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            text = 'package tide\nfunc Signal() {}\n'
            file = source('g', 'gauge.go', text, 'go')
            file['inventory'] = dict(status='OBSERVED', categories=[dict(category='DECLARATION', emitted=1, observed=1, excluded=0, unavailable=0)])
            ref = dict(id='g', scope='LOCAL')
            name = dict(file=ref, start=text.index('Signal'), end=text.index('Signal')+6)
            decl = dict(kind='FUNCTION', file=ref, origin='AUTHORED', name='Signal', name_span=name, span=name,
                        signature_status='KNOWN', parameters=[], results=[])
            occ = dict(kind='IDENTIFIER', file=ref, span=name, source_text='Signal', role='DECLARATION')
            records = [dict(family=k,id=i,data=d) for k,i,d in [('file','g',file),('declaration','op',decl),('occurrence','occ',occ)]]
            native = root/'native.json'
            write_json(native,dict(contract_version='go-native-v1',identity_version='go-id-v1',analysis=dict(assembler_revision='asm'),records=records))
            sha = hashlib.sha256(native.read_bytes()).hexdigest()
            write_json(root/'complete.json', dict(native_sha256=sha))
            write_json(root/'input.json',dict(repository=dict(revision='rev'), extractor=dict(revision='ext')))
            entry = dict(language='go', project='tide', repository='example:tide', revision='rev', cohort='fixture',
                         producer=dict(revision='ext',assembler_revision='asm'), native_path=str(native),package_root=str(root),
                         expected_bytes=native.stat().st_size, expected_sha256=sha)
            write_json(root/'subjects.json',dict(subjects=[entry]))
            write_json(root/'config.json',dict(numeric_threads=1))
            prepare(root/'subjects.json','go','tide',root/'config.json',root/'out')
            ev = read_json(root/'out/evidence.json')
            self.assertEqual(ev['population_ids'], ['g'])
            self.assertEqual(ev['inventories']['g']['state'], 'complete')
            fact = ev['operations']['op']
            self.assertEqual((fact['owner_id'],fact['name'],fact['input_atoms'],fact['output_atoms']),('g','Signal',[],[]))

    def test_javascript_physical_operation_across_contexts(self):
        text = 'function signal() {}'
        with tempfile.TemporaryDirectory() as temp:
            store=Store(Path(temp)/'spool')
            file=dict(source('j','signal.js',text,'javascript'),acquisition_status='ACQUIRED',decode_status='DECODED')
            store.add('source_files',file)
            for ext,key,val in [(0,'payload_kind','CONTEXT_CATALOG'),(1,'payload_kind','SOURCE_SEMANTICS'),(1,'source_file_id','j')]:
                store.add('extension_headers',dict(extension=ext,key=key,value=val))
            def leaf(family,ext,**data):
                store.add(family,dict(extension=ext,data=data))
            leaf('syntax_profiles',0,id='js')
            leaf('regions',1,id='r',file_id='j',language='JAVASCRIPT',context_ids=['a','b'],admission='INCLUDED')
            span=dict(file_id='j',start_original_byte=0,end_original_byte=len(text))
            for ctx in ('a','b'):
                leaf('contexts',0,id=ctx,syntax_profile_id='js')
                leaf('memberships',0,id='m'+ctx,file_id='j',context_id=ctx,region_ids=['r'],inclusion_state='INCLUDED')
                leaf('parse_units',1,id='u'+ctx,file_id='j',context_id=ctx,region_ids=['r'],coverage_complete=True,parse_status='PARSED_FULL')
                store.add('entities',dict(id='p'+ctx,kind='PROGRAM',file_id='j',span=span))
                store.add('entities',dict(id='op'+ctx,kind='EXECUTABLE',file_id='j',context_id=ctx,region_id='r',
                          origin='HANDWRITTEN',inclusion_state='INCLUDED',name_status='EXPLICIT',name='signal',owner_id='p'+ctx,span=span))
            ops,inventory,_,_=javascript_operations.read(store,{'j':file},None)
            op,=ops
            self.assertEqual(inventory['j']['state'],'complete')
            self.assertEqual((op['simple_name'],op['owner_entity_id'],op['native_operation_ids']),('signal','j',['opa','opb']))
            self.assertIsNone(op['signature'])
