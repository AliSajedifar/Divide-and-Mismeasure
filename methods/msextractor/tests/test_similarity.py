"""Incoming-call normalization and visibility at the native fitness boundary."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from msextractor.analysis.local import LocalStrAnalyzer
from msextractor.analysis.understand import UnderStrAnalyzer
from msextractor.metrics import Metrics


class StructuralSimilarity(unittest.TestCase):
    def similarity(self, calls):
        analyzer = LocalStrAnalyzer.__new__(LocalStrAnalyzer)
        analyzer.class_relations = np.array(calls)
        with np.errstate(all="raise"):
            analyzer.build_sim_matrix()
        return analyzer.get_matrix()

    def test_mixed_support(self):
        # Two supported directions for A/B, one for B/C, none for C/C.
        calls = [[0, 2, 0], [4, 0, 0], [0, 2, 0]]
        np.testing.assert_array_equal(self.similarity(calls), [[0, .75, 0], [.75, 0, .5], [0, .5, 0]])

    def test_constant_and_absent_calls(self):
        for calls, expected in [(np.ones((2, 2)), .5), (np.zeros((2, 2)), 0)]:
            np.testing.assert_array_equal(self.similarity(calls), np.full((2, 2), expected))
        with self.assertRaisesRegex(ValueError, "call counts"):
            self.similarity([[np.nan]])

    def test_public_interface_uses_declared_visibility(self):
        types = [Mock(), Mock()]
        for i, (entity, kind) in enumerate(zip(types, ["Public Class", "Private Class"])):
            entity.id.return_value = i
            entity.kind.return_value = kind
        db = Mock()
        db.ents.side_effect = [types, []]
        for entity in types:
            entity.refs.return_value = []
        structural = UnderStrAnalyzer(db)
        semantic = Mock()
        semantic.get_matrix.return_value = np.ones((2, 2))
        metrics = Metrics(structural, semantic)
        self.assertEqual(metrics.get_interface([0, 1]), [0])


if __name__ == "__main__":
    unittest.main()
