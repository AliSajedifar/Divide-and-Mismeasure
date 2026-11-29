"""BL-I02: actual pinned-helper regressions and synthetic map-reader cases.

Example capture: python -m tests.test_lexical_fixes --examples <new-output.json>
The capture command records observations; unittest asserts the corrected policy.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.fixtures import helper_config
from adapter import javascript
from adapter.lexical import Helper
from adapter.stream import Store
from common.io import ROOT, code_identity, write_json


PYTHON_CASES = {
    'escaped_backslash_n_control': 'title = "left\\nright"\nvalue = targetName()\n',
    'literal_U2028': 'title = "left\u2028right"\nvalue = targetName()\n',
    'literal_form_feed': 'title = "left\fright"\nvalue = targetName()\n',
}
JSX_CASES = {
    'lowercase_member': '<ui.Card/>',
    'nested_lowercase_member': '<ui.widgets.Card/>',
    'capitalized_control': '<Card/>',
    'markup_control': '<div/>',
    'attributes_expression_and_closing': '<ui.Card attr="literal">{expressionName}<div data-id="text"/><Card/></ui.Card>',
}


def actual_helper_examples(language, config):
    helper = Helper(language, config)
    cases = []
    try:
        for name, source in (PYTHON_CASES if language == 'python' else JSX_CASES).items():
            if language == 'python':
                raw = source.encode('utf-8')
                response = helper.request(bytes_base64=base64.b64encode(raw).decode('ascii'))
                slices = [{'spelling': t['spelling'], 'start': t['start'], 'end': t['end'], 'actual_slice': raw[t['start']:t['end']].decode('utf-8', errors='replace')} for t in response['identifiers']]
                extra = {'slices': slices, 'matching_slices': all(t['spelling'] == t['actual_slice'] for t in slices)}
            else:
                response = helper.request(text=source, syntax_profile={'parse_goal': 'MODULE', 'jsx': True})
                extra = {}
            cases.append({'case': name, 'source': source, 'response': response, **extra})
        return {'basis': 'actual installed helper over handwritten source; no real-subject incidence claim', 'handshake': helper.handshake, 'cases': cases}
    finally:
        helper.close()


def source_segment(va, vb, sa, sb):
    return {'kind': 'SOURCE', 'virtual_start_utf16': va, 'virtual_end_utf16': vb, 'source_span': {'file_id': 'file', 'start_utf8_byte': sa, 'end_utf8_byte': sb, 'start_original_byte': sa, 'end_original_byte': sb}}


def synthetic_segment(start, end):
    return {'kind': 'SYNTHETIC', 'virtual_start_utf16': start, 'virtual_end_utf16': end}


def map_cases():
    # ASCII here deliberately isolates authored mapping loss from Unicode mapping.
    return [
        dict(case='wholly_authored_control', raw='RealName', virtual='RealName', segments=[source_segment(0, 8, 0, 8)], tokens=[(0, 8)], expected_state='observed_nonempty', expected_tokens={'real': 1, 'name': 1}, expected_loss=None),
        dict(case='wholly_synthetic_control', raw='RealName', virtual='glue', segments=[synthetic_segment(0, 4)], tokens=[(0, 4)], expected_state='observed_empty', expected_tokens={}, expected_loss=None),
        dict(case='mixed_synthetic_authored_identifier', raw='RealName', virtual='glueRealName', segments=[synthetic_segment(0, 4), source_segment(4, 12, 0, 8)], tokens=[(0, 12)], expected_state='partial', expected_tokens={}, expected_loss='mixed_source_synthetic'),
        dict(case='disjoint_authored_identifier', raw='Real GAP Name', virtual='RealName', segments=[source_segment(0, 4, 0, 4), source_segment(4, 8, 9, 13)], tokens=[(0, 8)], expected_state='partial', expected_tokens={}, expected_loss='disjoint_source_ranges'),
        dict(case='incomplete_authored_coverage', raw='RealName', virtual='RealName', segments=[source_segment(0, 4, 0, 4)], tokens=[(0, 8)], expected_state='partial', expected_tokens={}, expected_loss='incomplete_source_coverage'),
        dict(case='valid_token_after_loss', raw='RealName SafeName', virtual='glueRealName SafeName', segments=[synthetic_segment(0, 4), source_segment(4, 21, 0, 17)], tokens=[(0, 12), (13, 21)], expected_state='partial', expected_tokens={'safe': 1, 'name': 1}, expected_loss='mixed_source_synthetic'),
        dict(case='missing_required_map', raw='RealName', virtual='RealName', segments=[], tokens=[(0, 8)], expected_state='unavailable', expected_tokens=None, expected_loss=None, omit_map=True),
    ]


def map_reader_example(case):
    """Exercise the unchanged production-reader entry point with a fake helper."""
    raw, virtual = case['raw'].encode('utf-8'), case['virtual']
    identifiers = [{'spelling': virtual[a:b], 'decoded_name': virtual[a:b], 'start': a, 'end': b} for a, b in case['tokens']]

    class SyntheticHelper:
        handshake = {'helper_version': 'synthetic-map-fixture', 'state': 'ready'}

        def request(self, **request):
            return {'state': 'complete', 'identifiers': identifiers, 'diagnostics': []}

        def close(self):
            pass

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        store = Store(root / 'scratch')
        file = {'id': 'file', 'path': 'fixture.js', 'encoding': 'UTF-8', 'parse_status': 'PARSED_FULL', 'original_content_base64': base64.b64encode(raw).decode('ascii'), 'original_hash': hashlib.sha256(raw).hexdigest(), 'original_byte_length': len(raw), 'canonical_utf8_text': case['raw']}
        store.add('source_files', file)
        for extension, header in [(0, {'payload_kind': 'CONTEXT_CATALOG'}), (1, {'payload_kind': 'SOURCE_SEMANTICS', 'source_file_id': 'file', 'container_coverage': 'FULL'})]:
            for key, value in header.items():
                store.add('extension_headers', {'extension': extension, 'key': key, 'value': value})
        for family, data in [('contexts', {'id': 'context', 'syntax_profile_id': 'profile'}), ('syntax_profiles', {'id': 'profile', 'parse_goal': 'MODULE', 'jsx': False}), ('memberships', {'id': 'membership', 'file_id': 'file', 'context_id': 'context', 'region_ids': ['region'], 'inclusion_state': 'INCLUDED'})]:
            store.add(family, {'extension': 0, 'data': data})
        store.add('regions', {'extension': 1, 'data': {'id': 'region', 'file_id': 'file', 'language': 'JAVASCRIPT', 'admission': 'INCLUDED', 'context_ids': ['context']}})
        store.add('parse_units', {'extension': 1, 'data': {'id': 'unit', 'file_id': 'file', 'context_id': 'context', 'region_ids': ['region'], 'parse_status': 'PARSED_FULL', 'syntax_profile_id': 'profile', 'source_map_id': 'map'}})
        if not case.get('omit_map'):
            for key, value in {'id': 'map', 'file_id': 'file', 'context_id': 'context', 'region_ids': ['region'], 'virtual_text': virtual, 'virtual_text_sha256': hashlib.sha256(virtual.encode('utf-8')).hexdigest(), 'virtual_utf16_length': len(virtual)}.items():
                store.add('map_headers', {'extension': 1, 'mapping': 0, 'key': key, 'value': value})
            for segment in case['segments']:
                store.add('map_segments', {'extension': 1, 'mapping': 0, 'data': segment})
        frozen = root / 'frozen.json'
        write_json(frozen, {'entries': [{'path': 'fixture.js', 'disposition': 'REQUIRED_NATIVE_SOURCE', 'semantic_input': True, 'sha256': file['original_hash']}]})
        with patch('adapter.javascript.Helper', return_value=SyntheticHelper()):
            units, calls, _, _ = javascript.read(store, {}, {'frozen_inventory': str(frozen)})
        return {'case': case['case'], 'raw_source': case['raw'], 'virtual_text': virtual, 'segments': case['segments'], 'synthetic_identifiers': identifiers, 'actual': units[0]['lexical'], 'entity_ids': [e['id'] for e in units], 'call_channel': calls}


def collect_examples():
    config = helper_config()
    return {'code_digest': code_identity(), 'python': actual_helper_examples('python', config), 'javascript_jsx': actual_helper_examples('javascript', config), 'javascript_mapping': {'basis': 'synthetic native fragments and helper response; actual production map/reader reduction, no Babel parse for these fragments', 'cases': [map_reader_example(c) for c in map_cases()]}}


class LexicalCorrections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = helper_config()

    def test_python_literal_separators_are_not_line_boundaries(self):
        examples = actual_helper_examples('python', self.config)
        for case in examples['cases']:
            with self.subTest(case=case['case']):
                self.assertEqual(case['response']['state'], 'complete')
                self.assertEqual([t['decoded_name'] for t in case['response']['identifiers']], ['title', 'value', 'targetName'])
                self.assertTrue(case['matching_slices'], case['slices'])
        self.assertIn('\u2028'.encode('utf-8'), PYTHON_CASES['literal_U2028'].encode('utf-8'))
        self.assertIn(b'\x0c', PYTHON_CASES['literal_form_feed'].encode('utf-8'))

    def test_babel_lowercase_member_receivers_and_markup_exclusions(self):
        expected = [['ui', 'Card'], ['ui', 'widgets', 'Card'], ['Card'], [], ['ui', 'Card', 'expressionName', 'Card']]
        for case, names in zip(actual_helper_examples('javascript', self.config)['cases'], expected):
            with self.subTest(case=case['case']):
                self.assertEqual(case['response']['state'], 'complete')
                tokens = case['response']['identifiers']
                self.assertEqual([t['decoded_name'] for t in tokens], names)
                self.assertEqual(len(tokens), len({(t['start'], t['end']) for t in tokens}))
                for token in tokens:
                    self.assertEqual(case['source'][token['start']:token['end']], token['spelling'])

    def test_reader_mapping_loss_is_partial_and_keeps_other_tokens(self):
        for case in map_cases():
            with self.subTest(case=case['case']):
                observed = map_reader_example(case)
                lexical = observed['actual']
                self.assertEqual(lexical['state'], case['expected_state'], lexical)
                self.assertEqual(lexical['tokens'], case['expected_tokens'])
                self.assertEqual(observed['entity_ids'], ['file'])
                self.assertEqual(observed['call_channel']['state'], 'available')
                self.assertEqual(observed['call_channel']['edges'], [])
                if case['expected_loss']:
                    self.assertEqual(lexical['mapping_loss_counts'], {case['expected_loss']: 1})
                    self.assertIn('authored_mapping_loss:' + case['expected_loss'], lexical['reason_codes'])
                elif case['expected_state'] != 'unavailable':
                    self.assertEqual(lexical['reason_codes'], [])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--examples', type=Path, required=True)
    args = parser.parse_args()
    result = collect_examples()
    args.examples.parent.mkdir(parents=True, exist_ok=True)
    with args.examples.open('x', encoding='utf-8') as file:
        json.dump(result, file, ensure_ascii=True, indent=2)
        file.write('\n')
    print(json.dumps({'output': str(args.examples.resolve()), 'code_digest': result['code_digest'], 'python_matching_slices': [c['matching_slices'] for c in result['python']['cases']], 'jsx_identifiers': [[t['decoded_name'] for t in c['response']['identifiers']] for c in result['javascript_jsx']['cases']], 'map_states': {c['case']: c['actual']['state'] for c in result['javascript_mapping']['cases']}}))
