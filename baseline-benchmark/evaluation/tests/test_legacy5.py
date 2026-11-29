import base64
import hashlib
import unittest
from collections import Counter,defaultdict
import tempfile
from pathlib import Path
from evaluation.final_io import read, Bindings
from evaluation.final_vendor.contracts import stable
from evaluation.tests.native_java_fixture import write_fixture
from evaluation.final5_run import make_slots,origin

class NativeLegacyChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        root = Path(cls.temp.name)
        write_fixture(root)
        cls.work = root / 'work'

    def test_fixed_schedule_and_bound_local_evaluator(self):
        contexts=[dict(context_id=f'java/{i}', cohort='JavaAdditional5_SourceNative') for i in range(5)];slots=[s for q in contexts for s in make_slots(q,[])]
        self.assertEqual(len(slots),230)
        for q in contexts:
            qs=[s for s in slots if s['context_id']==q['context_id']]
            self.assertEqual(len(qs),46)
            self.assertEqual(sum(s['family']=='ORG-PARENT' for s in qs),1)
            for r in range(5):
                rs=[s for s in qs if s['repetition']==r]
                self.assertEqual(len(rs),9)
                self.assertTrue(all(s['effective_seed']==r for s in rs))
            self.assertFalse(any(s['parent'] for s in qs))
        current = origin()
        for ref in current['files'] + current['bound_local_kernel_closure']:
            Bindings().verify(ref)
        self.assertEqual(current['evaluator_id'], stable(dict(files=current['files'], closure=current['bound_local_kernel_closure'])))

    def test_r2_r3_calls_match_independent_physical_site_census(self):
        for q in read(self.work/'INPUT_INDEX.json'):
            raw=read(self.work/'intake'/q['project']/'projection.json')
            data=read(q['input']['path']);ids={e['id'] for e in data['entities']}
            native={e['id']:e for e in raw['entities']};sites={s['id']:s for s in raw['invocation_sites']}
            def owner(x):
                while x is not None and x not in ids:x=native[x].get('owner_id')
                return x
            pairs=defaultdict(set)
            for row in raw['relations']:
                if row['kind']!='INVOKES_DECLARED':continue
                d=row['declared_target'];s=sites[row['site_id']]
                if d['status']!='RESOLVED_LOCAL' or d['target']['reference_kind']!='LOCAL' or d.get('_candidate_count',0):continue
                if s['kind'] not in ('METHOD_CALL','CONSTRUCTOR_CALL'):continue
                u,v=owner(row['source_id']),owner(d['target']['stable_id'])
                if u is not None and v is not None:
                    pairs[u,v].add((s['file_id'],s['span']['start_original_byte'],s['span']['end_original_byte'],s['kind']))
            self.assertEqual({(e['source_id'],e['target_id']):e['site_count'] for e in data['calls']['edges']},
                             {p:len(sites) for p,sites in pairs.items()})
            self.assertEqual(dict(pairs).keys(), {('port','port')})
            self.assertEqual(len(pairs['port','port']), 1)
            self.assertEqual(read(q['evidence']['path'])['graph']['count_mode'],'CALLSITE_TARGET_ENTITY')

    def test_source_name_signature_and_lexical_traces(self):
        for project in ['r2','r3']:
            q=next(q for q in read(self.work/'INPUT_INDEX.json') if q['project']==project)
            raw=read(self.work/'intake'/project/'projection.json');files={f['id']:f for f in raw['source_files']}
            exes={e['entity_id']:e for e in raw['executables']};dest=self.work/'inputs/JavaAdditional5_SourceNative/java'/project
            ops=read(dest/'operation_rows.json');trace=read(dest/'trace.json');data=read(q['input']['path'])
            self.assertTrue(all(e['lexical']['state']!='unavailable' for e in data['entities']))
            self.assertTrue(all(exes[o['operation_id']]['implicit'] is False for o in ops))
            declarations={d['base_entity_id']:d for e in raw['static'] for d in e['declarations'] if d['kind']=='EXECUTABLE_DETAIL'}
            for o in ops:
                d=declarations[o['operation_id']];span=d['name_span'];f=files[o['file_id']]
                source=base64.b64decode(f['original_content_base64'])
                self.assertEqual(source[span['start_original_byte']:span['end_original_byte']].decode(f['encoding']),o['simple_name'])
            lex=next(t for t in trace['lexical_and_calls'] if t['kind']=='lexical')
            self.assertIn('innermost',lex['route']);self.assertIn('JDT SimpleName',lex['route'])
            self.assertEqual(trace['lexical_details']['lexical_helper']['state'],'ready')

    def test_type_parameter_and_unknown_scope(self):
        root=self.work/'inputs/JavaAdditional5_SourceNative/java/r3';w=read(root/'R3_WITNESS.json')
        self.assertEqual(w['type_parameter']['kind'],'TYPE_PARAMETER')
        self.assertEqual(w['type_parameter']['owner_id'],w['owner']['id'])
        self.assertEqual(w['source_slice'],'T')
        data=read(root/'input.json');ev=read(root/'evidence.json')
        self.assertNotIn(w['type_parameter']['id'],{e['id'] for e in data['entities']})
        fact=ev['operations'][w['owner']['id']]
        self.assertEqual(fact['output_atoms'],['T']);self.assertIn('Class<T>',fact['input_atoms'])
        a=next(r for r in read(self.work/'NATIVE_INTAKE.json')['contexts'] if r['selection']['subject_id']=='r3')
        self.assertEqual(a['invocation_statuses']['UNRESOLVED'],1)
        self.assertEqual(a['selection']['native_mode'],'DEGRADED')
        self.assertEqual(a['static_schema_binding']['sha256'],hashlib.sha256(b'{"$id": "fixture/schema-r3"}').hexdigest())
        self.assertEqual(a['annotation']['wrappers'],['1.1.0'])

if __name__=='__main__':unittest.main()
