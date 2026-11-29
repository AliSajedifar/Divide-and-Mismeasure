import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from mono2micro_eval.supplementary import cover_ned, owner_cover_ned, source_axis
from mono2micro_eval.metrics.size import ned
from mono2micro_eval.adapters.mo2om import read
from mono2micro_eval.artifacts import Artifacts
from mono2micro_eval.wide import display_cells, completion, export_wide
from mono2micro_eval.contracts import InputError
from tests import test_cli_reporting
from mono2micro_eval.engine import evaluate


class CoverSizeTests(unittest.TestCase):
    def test_disjoint_reduction_and_band_boundaries(self):
        membership={str(i):'band' for i in range(5)}
        membership.update({str(i+5):'large' for i in range(21)})
        value=cover_ned(membership.items())
        self.assertEqual(value['value'],21/26)
        self.assertEqual(value['value'],ned(membership,'TYPE',{'policy_id':'fixture','semantics':'JAVA_CLASS'})['value'])
        self.assertEqual(cover_ned((str(i),'a') for i in range(20))['value'],0)

    def test_duplicate_overlap_noise_and_empty(self):
        pairs=[('a','x'),('a','x'),('a','y'),('b','x'),('outlier',None)]
        result=cover_ned(pairs)
        self.assertEqual(result['support']['sizes'],{'x':2,'y':1})
        self.assertEqual(result['support']['membership_mass'],3)
        self.assertEqual(result['support']['distinct_assigned_entities'],2)
        self.assertEqual(result['support']['duplicated_membership_mass'],1)
        self.assertEqual(result['support']['exact_duplicate_pairs_removed'],1)
        self.assertEqual(cover_ned([('a',None)])['status'],'UNDEFINED')

    def test_native_adapter_preserves_axis_and_removes_only_noise(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)
            (p/'axis.json').write_text('{"z":{},"a":{},"m":{}}')
            (p/'output.json').write_text('{"microservices":[[0,0,1],[-1],[1]]}')
            candidate=read({'artifacts':{'axis':{'path':'axis.json'},'assignment':{'path':'output.json'}}},Artifacts(p))[0]
            result=cover_ned((k,s) for k,s,_ in candidate.memberships)
            self.assertEqual(candidate.memberships[0],('z','0',0))
            self.assertEqual(result['support']['sizes'],{'0':1,'1':2})
            self.assertNotIn('-1',result['support']['sizes'])

    def test_owner_union_keeps_split_types_and_implicit_service(self):
        pairs=[('e1','a'),('e2','a'),('e3','b'),('implicit','c')]
        owners={'e1':'T','e2':'T','e3':'T','implicit':'U'}
        result=owner_cover_ned(pairs,owners,{'T','U'},{'e1','e2','e3'})
        self.assertEqual(result['support']['sizes'],{'a':1,'b':1,'c':1})
        self.assertEqual(result['support']['split_TYPE_count'],1)
        self.assertEqual(result['support']['unique_TYPE_count'],2)
        self.assertEqual(result['support']['services_without_named_operations'],['c'])
        self.assertEqual(result['support']['owner_deduplications_within_services'],1)

    def test_source_axis_detects_disagreement_between_owner_fields(self):
        class Store:
            def json(self, ref, with_observation=False):
                data={'analysis':{'schema_version':'2.1'},'repository_snapshots':[{'id':'snap'}],
                      'entities':[{'id':'T','kind':'TYPE','inclusion_state':'INCLUDED'},
                                  {'id':'e','kind':'EXECUTABLE','inclusion_state':'INCLUDED','owner_id':'different'}],
                      'executables':[{'entity_id':'e','owner_type_id':'T','executable_kind':'METHOD','implicit':False,'origin':'HANDWRITTEN'}]}
                return data, {'observed_sha256':'source'}
        project={'evidence':{},'evidence_format':'java-canonical-2.1','source_snapshot_id':'snap','inventory_complete':True}
        axis,ev,owners,ops,data=source_axis(project,Store())
        result=owner_cover_ned([('e','s')],owners,ev['units']['TYPE'],ops)
        self.assertEqual(result['reason_code'],'CONTRADICTORY_OWNER_LINK')
        self.assertIsNone(result['value'])

    def test_missing_or_contradictory_owner_never_produces_partial_number(self):
        for owners,reason in [({},'OWNER_LINK_NOT_AVAILABLE'),({'e':None},'CONTRADICTORY_OWNER_LINK'),({'e':'bad'},'OWNER_TYPE_NOT_ELIGIBLE')]:
            result=owner_cover_ned([('e','a')],owners,{'T'})
            self.assertIsNone(result['value']);self.assertEqual(result['reason_code'],reason)


class WideTests(unittest.TestCase):
    def fixture(self):
        views={'full':{'policy':'full','panel':'entity','unit':'TYPE','base_count':4,'scored_count':4,'base_population':'base','scored_population':'base'},
               'partial':{'policy':'assigned_only_v1','panel':'entity','unit':'TYPE','base_count':4,'scored_count':3,'base_population':'base','scored_population':'part'}}
        full={'run_id':'r','candidate_id':'c','family':'NED','component':None,'view_id':'full','result_id':'original','metric_id':'NED_entity_5_20_v1','profile_version':'1.2','status':'UNAVAILABLE','reason_code':'INCOMPLETE_HARD_ASSIGNMENT','scope_status':'PARTIAL','main_table_eligible':False,'comparability_key':'original-group','value':None}
        partial=dict(full,view_id='partial',result_id='diagnostic',status='VALUE',reason_code=None,value=1.0,comparability_key='partial-group')
        return {'views':views},[full,partial]

    def test_partial_preserves_ids_population_and_eligibility(self):
        m,rows=self.fixture();before=copy.deepcopy((m,rows))
        c=display_cells(m,rows)[0]
        self.assertEqual((m,rows),before)
        self.assertEqual((c['original_result_id'],c['result_id']),('original','diagnostic'))
        self.assertEqual(c['scope_status'],'PARTIAL');self.assertFalse(c['main_table_eligible'])
        self.assertEqual((c['base_count'],c['scored_count']),(4,3))
        self.assertEqual(c['comparability_group'],'partial-group')
        self.assertEqual(completion([c])['numeric_partial_cells'],1)

    def test_ineligible_or_mismatched_substitute_is_not_selected(self):
        m,rows=self.fixture();rows[0]['reason_code']='OTHER_BLOCKER'
        self.assertIsNone(display_cells(m,rows)[0]['value'])
        rows[0]['reason_code']='INCOMPLETE_HARD_ASSIGNMENT';m['views']['partial']['unit']='EXECUTABLE'
        with self.assertRaises(InputError):display_cells(m,rows)

    def test_packet_only_export_never_loads_sources_and_keeps_old_render(self):
        helper=test_cli_reporting.IntegrationTests()
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);_,request=helper.request(folder);packet=folder/'packet'
            self.assertEqual(evaluate(request,packet),0)
            original=(packet/'report.html').read_bytes()
            with patch('mono2micro_eval.engine.evidence.load',side_effect=AssertionError('Packet-only export accessed source')):
                counts=export_wide(packet,folder/'wide')
            self.assertEqual(counts['representatives']['requested_cells'],10)
            self.assertEqual(counts['representatives']['numeric_full_cells'],10)
            self.assertEqual((packet/'report.html').read_bytes(),original)
            self.assertIn('structural_unit',(folder/'wide/representative_matrix.csv').read_text())


if __name__=='__main__':unittest.main()
