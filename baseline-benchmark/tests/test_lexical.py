import base64
import unittest
from tests.fixtures import helper_config
from collections import Counter
from common.io import ROOT
from adapter.coordinates import AuthoredMappingLoss, Coordinates, map_token
from adapter.lexical import Helper, aggregate, terms
from adapter.java import innermost


class Lexical(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config=helper_config()

    def test_unicode_coordinates_and_aggregation(self):
        text='a😀é\r\nName'
        c=Coordinates(text,b'\xef\xbb\xbf'+text.encode(),'utf-8')
        self.assertEqual(c.u16_to_utf8[3],5)
        self.assertEqual(c.u16_to_original[3],8)
        with self.assertRaises(KeyError): _=c.u16_to_utf8[2]
        self.assertEqual(terms('HTTPServer_user42Account','java'),['http','server','user','account'])
        self.assertEqual(aggregate(['complete'],Counter())['state'],'observed_empty')
        self.assertEqual(aggregate(['unavailable'],Counter())['tokens'],None)
        self.assertEqual(aggregate(['complete','unavailable'],Counter())['state'],'partial')
        self.assertEqual(aggregate(['partial'],Counter())['state'],'partial')
        coords=Coordinates('alpha + beta')
        seg=[dict(kind='SYNTHETIC',virtual_start_utf16=0,virtual_end_utf16=2),dict(kind='SOURCE',virtual_start_utf16=2,virtual_end_utf16=7,source_span=dict(start_utf8_byte=0,start_original_byte=0,end_original_byte=5))]
        with self.assertRaisesRegex(AuthoredMappingLoss, 'mixed_source_synthetic'):
            map_token(0,3,seg,coords)
        self.assertEqual(map_token(2,7,seg,coords),(0,5))
        self.assertIsNone(map_token(1,2,seg,coords))

    def test_python_import_interpolations_and_newlines(self):
        h=Helper('python',self.config)
        try:
            text='from thing import (HiddenName,\r\n OtherName)\r\nmatch = 2\r\nvalue = f"literal {visibleName:{widthName}}"\r\nother = t"{templateName}"\r\n# commentName\r\n'
            raw=b'\xef\xbb\xbf'+text.encode()
            r=h.request(bytes_base64=base64.b64encode(raw).decode())
            self.assertEqual(r['state'],'complete',r)
            names=[t['decoded_name'] for t in r['identifiers']]
            self.assertIn('visibleName',names)
            self.assertIn('widthName',names)
            self.assertIn('templateName',names)
            self.assertIn('match',names)
            self.assertNotIn('HiddenName',names)
            self.assertNotIn('commentName',names)
            for token in r['identifiers']:
                self.assertEqual(raw[token['start']:token['end']].decode(),token['spelling'])
            invalid=h.request(bytes_base64=base64.b64encode(b'def broken(:\n').decode())
            self.assertEqual(invalid['state'],'unavailable')
        finally: h.close()

    def test_java_nested_and_exclusions(self):
        h=Helper('java',self.config)
        try:
            text='package excluded; import sample.Hidden; /** docName */ class Outer { int outerValue; class Inner { int innerValue; void use(){innerValue++;} } }'
            r=h.request(text=text,syntax_profile={'compiler_level':'21','compiler_options':{}})
            self.assertEqual(r['state'],'complete',r)
            names=[t['decoded_name'] for t in r['identifiers']]
            self.assertEqual(names.count('innerValue'),2)
            self.assertNotIn('Hidden',names)
            self.assertNotIn('docName',names)
            rows=[dict(id='outer',span=dict(start_utf8_byte=text.index('class Outer'),end_utf8_byte=len(text))),dict(id='inner',span=dict(start_utf8_byte=text.index('class Inner'),end_utf8_byte=len(text)-2))]
            token=next(t for t in r['identifiers'] if t['decoded_name']=='innerValue')
            self.assertEqual(innermost(token['start'],token['end'],rows),'inner')
        finally: h.close()

    def test_babel_import_literals_jsx_and_escapes(self):
        h=Helper('javascript',self.config)
        try:
            text='import Hidden from "pkg"; const \\u0061lphaName = sourceName; const out = <Widget attr="literalName">{alphaName}</Widget>; // commentName'
            r=h.request(text=text,syntax_profile={'parse_goal':'MODULE','jsx':True})
            self.assertEqual(r['state'],'complete',r)
            names=[t['decoded_name'] for t in r['identifiers']]
            self.assertIn('alphaName',names)
            self.assertIn('Widget',names)
            for name in ('Hidden','literalName','attr','commentName'): self.assertNotIn(name,names)
            self.assertEqual(next(t for t in r['identifiers'] if t['spelling'].startswith('\\'))['decoded_name'],'alphaName')
        finally: h.close()
