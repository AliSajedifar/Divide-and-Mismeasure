"""BL-F02 dependency-local production-dispatch regressions; synthetic inputs only."""
import copy
import unittest
from unittest.mock import patch

from evaluation.final_contract import CONFIG, IDS, KEYS, dispatch
from evaluation.final_vendor.contracts import InputError
from evaluation.final_vendor.publication_metrics import complete_signature


MEMBERSHIP = {'a': '0', 'b': '1'}
VALUES = dict(zip(KEYS, [-0.5, 1.0, 0.5, 1.0, 0.0, 1.0, 1.0]))
STRUCTURAL = ('SM', 'Static_ICP', 'IFN')
COHESION = ('CHD', 'CHM_E')


def scenarios():
    """The seven supplied review probes, embedded for standalone replay."""
    base = dict(population_ids=['a', 'b'], operations={},
        inventories={u: dict(state='complete', eligible_operation_count=0) for u in MEMBERSHIP},
        graph=dict(available=True, valid=True, complete=True,
                   count_mode='CALLSITE_TARGET_ENTITY', positive_pairs=[['a', 'b', 1]]))
    cases = {'valid_control': base}
    x = copy.deepcopy(base); x['graph']['valid'] = False
    cases['preclassified_invalid_graph_control'] = x
    x = copy.deepcopy(base); x['graph']['positive_pairs'] = [['a', 'not_in_population', 1]]
    cases['dangling_claimed_in_scope_graph_endpoint'] = x
    x = copy.deepcopy(base); x['graph']['positive_pairs'] = [['a', 'b', 0]]
    cases['zero_claimed_positive_call_count'] = x
    x = copy.deepcopy(base)
    x['operations']['o'] = dict(id='o', name='getItem', owner_id='a', inventory_known=True,
        signature_known=True, input_atoms=['x'], output_atoms=[None])
    x['inventories']['a']['eligible_operation_count'] = 1
    cases['explicit_signature_invalid_return_atom'] = x
    x = copy.deepcopy(base)
    x['operations']['o'] = dict(id='o', name='getItem', owner_id='a', inventory_known=True,
        signature_known=False, signature_evidence=dict(parameters=None, returns=None))
    x['inventories']['a']['eligible_operation_count'] = 1
    cases['honest_unknown_signature_control'] = x
    x = copy.deepcopy(base)
    x['inventories']['a'] = dict(state='unknown', eligible_operation_count=1)
    x['operations']['o'] = dict(id='o', owner_id='a', name='getItem', inventory_known=False,
                               signature_known=False)
    cases['genuinely_unknown_operation_inventory'] = x
    return cases


class DispatcherLocalityChecks(unittest.TestCase):
    def assert_values(self, result, metrics=KEYS):
        self.assertEqual(list(result), KEYS)
        for metric in metrics:
            with self.subTest(metric=metric):
                self.assertEqual(result[metric]['status'], 'VALUE')
                self.assertIsNone(result[metric]['reason_code'])
                self.assertEqual(result[metric]['value'], VALUES[metric])
                self.assertEqual(result[metric]['metric_id'], IDS[metric])

    def assert_local(self, result, failed, status, reason):
        self.assert_values(result, [m for m in KEYS if m not in failed])
        for metric in failed:
            with self.subTest(metric=metric):
                self.assertEqual(result[metric]['status'], status)
                self.assertEqual(result[metric]['reason_code'], reason)
                self.assertIsNone(result[metric]['value'])
                self.assertIsNone(result[metric]['raw_value'])
                self.assertEqual(result[metric]['metric_id'], IDS[metric])

    def test_valid_control_and_success_support(self):
        r = dispatch(MEMBERSHIP, scenarios()['valid_control'])
        self.assert_values(r)
        self.assertEqual(r['SM']['support']['blocks'], [['0', '1', 1]])
        self.assertEqual(r['SM']['support']['service_sizes'], {'0': 1, '1': 1})
        self.assertEqual(r['IFN']['support']['provider_ids'], {'0': [], '1': ['b']})
        self.assertEqual(r['IFN']['support']['provider_incidence_count'], 1)
        for metric in COHESION:
            self.assertEqual(r[metric]['support']['fallback_service_fraction'], 1)
            self.assertEqual(r[metric]['support']['fallback_additive_share'], 1)
            self.assertEqual(r[metric]['support']['service_pair_counts'], {'0': 0, '1': 0})
            self.assertIn('NO_COMPARABLE_OPERATION_PAIRS', r[metric]['evidence_flags'])
        self.assertIsNone(r['CHM_E']['support']['unknown_signature_fraction'])
        self.assertFalse(CONFIG['reference_metrics_enabled'])
        self.assertFalse(CONFIG['ai_agreement_enabled'])

    def test_preclassified_invalid_graph(self):
        r = dispatch(MEMBERSHIP, scenarios()['preclassified_invalid_graph_control'])
        self.assert_local(r, STRUCTURAL, 'INVALID', 'INVALID_CALL_GRAPH')

    def test_bad_in_scope_graph_endpoint(self):
        r = dispatch(MEMBERSHIP, scenarios()['dangling_claimed_in_scope_graph_endpoint'])
        self.assert_local(r, STRUCTURAL, 'INVALID', 'INVALID_CALLABLE_ENDPOINT')

    def test_invalid_positive_count(self):
        r = dispatch(MEMBERSHIP, scenarios()['zero_claimed_positive_call_count'])
        self.assert_local(r, STRUCTURAL, 'INVALID', 'INVALID_CALL_COUNT')

    def test_invalid_explicit_signature(self):
        r = dispatch(MEMBERSHIP, scenarios()['explicit_signature_invalid_return_atom'])
        self.assert_local(r, ('CHM_E',), 'INVALID', 'INVALID_SIGNATURE_ATOMS')
        self.assertIsNone(r['CHM_E']['support']['unknown_signature_fraction'])
        # Inventory is complete: F and pair counts remain known even though U is not.
        self.assertEqual(r['CHM_E']['support']['fallback_service_fraction'], 1)
        self.assertIsNone(r['CHM_E']['support']['fallback_additive_share'])

    def test_honest_unknown_signature(self):
        ev = scenarios()['honest_unknown_signature_control']
        r = dispatch(MEMBERSHIP, ev)
        self.assert_values(r)
        self.assertEqual(r['CHM_E']['support']['unknown_signature_fraction'], 1)
        self.assertEqual(r['CHM_E']['support']['unknown_operation_count'], 1)
        self.assertIn('CONSERVATIVE_NONMATCHING_UNKNOWN_SIGNATURE_EVIDENCE', r['CHM_E']['evidence_flags'])
        op = ev['operations']['o']
        first = complete_signature(op)
        second = complete_signature(dict(op, id='other'))
        self.assertFalse(first[0] & second[0]); self.assertFalse(first[1] & second[1])
        op['signature_evidence'] = dict(parameters=[dict(name='x', type=None), dict(name='y', type=None)],
                                         returns=[None, None])
        inputs, outputs, _ = complete_signature(op)
        self.assertEqual(len([t for t in inputs if isinstance(t, tuple)]), 2)
        self.assertEqual(len(outputs), 2)

    def assert_unknown_inventory(self, ev, observed):
        original = copy.deepcopy(ev)
        r = dispatch(MEMBERSHIP, ev)
        self.assert_local(r, COHESION, 'UNAVAILABLE', 'OPERATION_INVENTORY_NOT_AVAILABLE')
        for metric in COHESION:
            support = r[metric]['support']
            for key in ('fallback_service_fraction', 'fallback_additive_share', 'service_pair_counts',
                        'unique_scored_operation_count', 'operation_membership_count'):
                self.assertIsNone(support[key])
            self.assertEqual(support['observed_operation_count'], observed)
        self.assertIsNone(r['CHM_E']['support']['unknown_signature_fraction'])
        self.assertEqual(ev, original)

    def test_genuinely_unknown_inventory(self):
        self.assert_unknown_inventory(scenarios()['genuinely_unknown_operation_inventory'], 1)

    def test_unknown_inventory_without_observations_or_at_operation(self):
        ev = scenarios()['genuinely_unknown_operation_inventory']
        ev['operations'] = {}
        self.assert_unknown_inventory(ev, 0)
        ev = scenarios()['genuinely_unknown_operation_inventory']
        ev['inventories']['a']['state'] = 'complete'
        self.assert_unknown_inventory(ev, 1)

    def test_missing_and_incomplete_graphs(self):
        for graph, reason in [(None, 'CALL_GRAPH_NOT_AVAILABLE'),
                              ({'available': False}, 'CALL_GRAPH_NOT_AVAILABLE'),
                              ({'available': True, 'complete': False, 'valid': False}, 'DECLARED_CALL_SCOPE_INCOMPLETE')]:
            with self.subTest(graph=graph):
                ev = scenarios()['valid_control']; ev['graph'] = graph
                self.assert_local(dispatch(MEMBERSHIP, ev), STRUCTURAL, 'UNAVAILABLE', reason)

    def test_shared_identity_failures_still_reject(self):
        for field, value, reason in [('owner_id', 'unknown', 'UNKNOWN_OPERATION_OWNER'),
                                      ('id', 'contradiction', 'OPERATION_ID_MISMATCH')]:
            with self.subTest(field=field):
                ev = scenarios()['honest_unknown_signature_control']
                ev['operations']['o'][field] = value
                ev['graph']['valid'] = False
                with self.assertRaises(InputError) as error:
                    dispatch(MEMBERSHIP, ev)
                self.assertEqual(error.exception.reason, reason)
        for membership in [{'a': '0'}, {'a': '0', 'unknown': '1'}]:
            with self.subTest(membership=membership), self.assertRaises(InputError) as error:
                dispatch(membership, scenarios()['valid_control'])
            self.assertEqual(error.exception.reason, 'INCOMPLETE_BASELINE_PARTITION')

    def test_combined_failures_preserve_sizes(self):
        ev = scenarios()['explicit_signature_invalid_return_atom']
        ev['graph']['positive_pairs'][0][2] = 0
        r = dispatch(MEMBERSHIP, ev)
        self.assert_values(r, ('NED_5_20', 'NED_R', 'CHD'))
        self.assertEqual(r['CHM_E']['status'], 'INVALID')
        for metric in STRUCTURAL:
            self.assertEqual(r[metric]['status'], 'INVALID')

    def test_unrelated_exceptions_are_not_swallowed(self):
        with patch('evaluation.final_contract.validate_graph', side_effect=RuntimeError('sentinel')):
            with self.assertRaisesRegex(RuntimeError, 'sentinel'):
                dispatch(MEMBERSHIP, scenarios()['valid_control'])
        with patch('evaluation.final_contract.hard_measure', side_effect=InputError('SHARED_SENTINEL')):
            with self.assertRaises(InputError) as error:
                dispatch(MEMBERSHIP, scenarios()['valid_control'])
            self.assertEqual(error.exception.reason, 'SHARED_SENTINEL')


if __name__ == '__main__':
    unittest.main()
