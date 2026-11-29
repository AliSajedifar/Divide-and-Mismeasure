"""Strict JSON and JSONC cases used by the BL-F04 acceptance checks."""
import base64
import hashlib
import unittest

from adapter.data_lexical import observed_data_lexical
from evaluation.final_vendor.contracts import InputError


def fixture(raw):
    sha=hashlib.sha256(raw).hexdigest()
    e=dict(id='data',file_id='data',path='settings.jsonc')
    n=dict(e,original_hash=sha,original_byte_length=len(raw),original_content_base64=base64.b64encode(raw).decode(),
        inclusion_state='INCLUDED',ownership='FIRST_PARTY',acquisition_status='ACQUIRED',decode_status='DECODED',region_ids=[])
    c=dict(entity_id='data',path=e['path'],source_sha256=sha,byte_length=len(raw),classification='KNOWN_EMPTY_NAMED_OPERATION_INVENTORY')
    return e,n,c,sha


class JSONGuards(unittest.TestCase):
    observations = {}

    def test_invalid_constants_nested_and_top_level_values(self):
        results=[]
        for token in ['NaN','Infinity','-Infinity']:
            for raw in ['{"x":'+token+'}','{"outer":[{"x":'+token+'}]}','['+token+']']:
                with self.subTest(raw=raw),self.assertRaisesRegex(ValueError,'NONSTANDARD_JSON_CONSTANT') as caught:
                    observed_data_lexical(*fixture(raw.encode()))
                results.append(dict(source=raw,error=str(caught.exception)))
        self.observations['invalid_json_constants']=results

    def test_valid_controls_and_other_failures(self):
        valid=[b'{"null":null,"t":true,"f":false,"n":-12.5e2}',
               b'{"q":"NaN Infinity -Infinity","code":"const meaningfulName = otherName;"}',
               b'{"url":"https://example.test//path","escaped":"say \\"hello\\""}',
               b'/* supported */ {"x":1, // supported\n "y":[2,3]}',b'[]',b'{}']
        for raw in valid:
            result=observed_data_lexical(*fixture(raw));self.assertEqual((result['state'],result['tokens']),('observed_empty',{}))
        invalid=[b'const meaningfulName = otherName;',b'{"broken":',b'null',b'"NaN"',b'/* unclosed']
        for raw in invalid:
            with self.assertRaises((ValueError,InputError)):observed_data_lexical(*fixture(raw))
        for field,value in [('original_hash','wrong'),('original_byte_length',1),('id','wrong'),('path','wrong.json'),
                            ('acquisition_status','FAILED'),('decode_status','FAILED'),('ownership','THIRD_PARTY'),
                            ('inclusion_state','EXCLUDED'),('region_ids',['code'])]:
            e,n,c,h=fixture(b'{}');n[field]=value
            with self.assertRaises((ValueError,InputError)):observed_data_lexical(e,n,c,h)
        self.observations['json_controls']={'valid_observed_empty':[x.decode() for x in valid],
            'invalid_grammar_and_root_rejected':[x.decode() for x in invalid],
            'binding_status_region_failures_rejected':9,'parser_runs':0}
