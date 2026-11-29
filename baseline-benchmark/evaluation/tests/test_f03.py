"""Focused BL-F03 lexical contract and completed-run integration checks."""
import base64
import copy
import hashlib
import unittest
from tests.fixtures import helper_config
from adapter.data_lexical import observed_data_lexical
from adapter.lexical import Helper, count_identifiers
from common.io import ROOT, digest
from common.contracts import validate_input
from tfidf_km_id.run import fit_text
from evaluation.final_io import read


class DataLexical(unittest.TestCase):
    def fixture(self,raw=b'{"fakeLabel":"const codeName = valueName",/* commentName */"key":1}'):
        sha=hashlib.sha256(raw).hexdigest()
        e=dict(id='data',file_id='data',path='settings.json')
        n=dict(e,original_hash=sha,original_byte_length=len(raw),original_content_base64=base64.b64encode(raw).decode(),
            inclusion_state='INCLUDED',ownership='FIRST_PARTY',acquisition_status='ACQUIRED',decode_status='DECODED',region_ids=[])
        c=dict(entity_id='data',path=e['path'],source_sha256=sha,byte_length=len(raw),classification='KNOWN_EMPTY_NAMED_OPERATION_INVENTORY')
        return e,n,c,sha

    def test_data_strings_comments_are_not_features(self):
        row=observed_data_lexical(*self.fixture())
        self.assertEqual((row['state'],row['tokens']),('observed_empty',{}))

    def test_missing_invalid_hash_id_length_and_regions_remain_blocked(self):
        for key,value in [('original_hash','wrong'),('original_byte_length',1),('id','other'),('region_ids',['code']),('acquisition_status','FAILED')]:
            with self.subTest(key=key):
                e,n,c,s=self.fixture();n[key]=value
                with self.assertRaises(ValueError):observed_data_lexical(e,n,c,s)
        for raw in [b'{"broken":',b'const validIdentifier = otherIdentifier;',b'// no observed JSON']:
            with self.assertRaises(ValueError):observed_data_lexical(*self.fixture(raw))

    def test_constant_without_named_operation_has_identifiers(self):
        helper=Helper('javascript',helper_config())
        try:
            response=helper.request(text='const meaningfulName = otherName; // fakeLabel',syntax_profile=dict(parse_goal='SCRIPT',jsx=False))
            self.assertEqual(response['state'],'complete')
            counts=count_identifiers(response['identifiers'],'javascript')
            self.assertIn('meaningful',counts);self.assertNotIn('fake',counts)
        finally:helper.close()

    def test_mixed_zero_row_preserves_N_and_all_empty_is_unavailable(self):
        d=dict(entities=[dict(lexical=dict(tokens={'alpha':2})),dict(lexical=dict(tokens={}))])
        matrix,v=fit_text(d);self.assertEqual(matrix.shape,(2,1));self.assertEqual(matrix[1].nnz,0)
        with self.assertRaisesRegex(ValueError,'all_empty_vocabulary'):fit_text(dict(entities=[dict(lexical=dict(tokens={}))]))



class ActualBindings(unittest.TestCase):
    def test_c0_languages_and_cohort_keys_do_not_collide(self):
        from tests.fixtures import normalized
        from scripts.report_example import check_evidence
        from evaluation.final_vendor.contracts import stable

        identities = []
        for language in ('java', 'javascript', 'go', 'python'):
            data = normalized()
            data['language'] = language
            data['input_id'] = digest({k:v for k,v in data.items() if k != 'input_id'})
            validate_input(data)
            ids = [row['id'] for row in data['entities']]
            evidence = {key:data[key] for key in ('input_id', 'population_id', 'artifact_set_id')}
            evidence['population_ids'] = ids
            evidence['evidence_id'] = stable(evidence)
            check_evidence(data, evidence)
            self.assertTrue(all(e['lexical']['state'] != 'unavailable' for e in data['entities']))
            identities.append(data['input_id'])
        self.assertEqual(len(set(identities)), 4)
        self.assertNotEqual(digest(['Core20', identities[0]]), digest(['PetClinicC0', identities[0]]))
