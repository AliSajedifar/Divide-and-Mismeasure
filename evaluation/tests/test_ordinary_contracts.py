"""Small independent checks for the ordinary route and the selected seven-column policy."""
import json
from math import log, sqrt
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from mono2micro_eval.summary import summary

from mono2micro_eval.contracts import InputError
from mono2micro_eval.source_entity import hard_measure
from scripts.verify_packet import verify


ROOT = Path(__file__).resolve().parents[1]

# Run in a clean interpreter. Only staged inputs/package and the Python runtime
# may be opened or enumerated. An absolute campaign/cache reference fails here.
STAGED_CLI = """
import os, runpy, sys
from pathlib import Path
stage = Path.cwd().resolve()
allowed = [stage, Path(sys.base_prefix).resolve()]
def check(event, args):
    if event in ('open', 'os.listdir', 'os.scandir') and isinstance(args[0], (str, bytes)):
        path = Path(os.fsdecode(args[0])).resolve()
        if not any(path.is_relative_to(root) for root in allowed):
            raise AssertionError(f'Unexpected file access during {event}: {path}')
sys.addaudithook(check)
sys.path.insert(0, str(stage))
runpy.run_module('mono2micro_eval', run_name='__main__', alter_sys=True)
"""


class OrdinaryContracts(unittest.TestCase):
    def test_native_axis_to_packet_and_offline_report(self):
        with tempfile.TemporaryDirectory(prefix="Evaluation contracts ") as tmp:
            root = Path(tmp)
            from importlib.resources import files
            shutil.copytree(Path(str(files("mono2micro_eval"))), root / "mono2micro_eval",
                            ignore=shutil.ignore_patterns("__pycache__"))
            inputs = root / "input"
            shutil.copytree(ROOT / "examples/dispatch", inputs)
            request = inputs / "request.json"
            data = json.loads(request.read_bytes())
            data["replay_run_id"] = "dispatch-example"
            request.write_text(json.dumps(data), encoding="utf-8")

            def cli(*args):
                result = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", STAGED_CLI, *args],
                                        cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            cli("evaluate", "--manifest", "input/request.json", "--out", "packet", "--replay", "slice.json")
            replay = json.loads((root / "slice.json").read_bytes())
            self.assertEqual(replay["hard_memberships"],
                             {"type:desk": "2", "type:stock": "0", "type:order": "2"})
            self.assertEqual([(x["native_key"], x["native_ordinal"], x["canonical_id"])
                              for x in replay["native_alias_canonical_pairs"]],
                             [("Desk", 0, "type:desk"), ("Stock", 1, "type:stock"), ("Order", 2, "type:order")])
            rows = [json.loads(line) for line in (root / "packet/results.jsonl").read_bytes().splitlines()]
            self.assertEqual(len({r["result_id"] for r in rows}), 10)
            # One internal pair in the size-two service, two directed pairs to
            # the same provider. Name intersection {Order}, signature inputs
            # equal, return sets disjoint. The singleton contributes one.
            expected = {"SM": 1/8 - 1/2, "IFN": 1/2, "ICP": (2+log(2))/(3+log(6)),
                        "NED": 1, "CHD": 2/3, "CHM": 3/4}
            numeric = {r["family"]: r["value"] for r in rows if r["status"] == "VALUE"}
            self.assertEqual(numeric.keys(), expected.keys())
            for key, value in expected.items():
                self.assertAlmostEqual(numeric[key], value, delta=1e-14)
            for row in rows:
                if row["family"] in ("ARI", "PairPRF"):
                    self.assertEqual((row["status"], row["reason_code"], row["value"]),
                                     ("UNAVAILABLE", "REFERENCE_POLICY_NOT_AVAILABLE", None))

            # A second native partition changes the answer with identical evidence.
            native = inputs / "native-result.json"
            changed = json.loads(native.read_bytes())
            changed[0]["clusters"] = [0, 0, 0]
            native.write_text(json.dumps(changed), encoding="utf-8")
            cli("evaluate", "--manifest", "input/request.json", "--out", "one-service")
            single = [json.loads(line) for line in (root / "one-service/results.jsonl").read_bytes().splitlines()]
            sm = next(row for row in single if row["family"] == "SM")
            self.assertEqual((sm["status"], sm["value"], sm["reason_code"]),
                             ("UNDEFINED", None, "SINGLE_SERVICE_BASELINE_UNDEFINED"))
            self.assertEqual(next(r["value"] for r in single if r["family"] == "ICP"), 0)

            # Render using only the two canonical packet files at a new path.
            offline = root / "copied packet"
            offline.mkdir()
            for name in ("manifest.json", "results.jsonl"):
                shutil.copy2(root / "packet" / name, offline)
            inputs.rename(root / "retired input")
            cli("report", "--results", "copied packet", "--out", "review.html")
            self.assertEqual((root / "review.html").read_bytes(), (root / "packet/report.html").read_bytes())
            count, statuses, _ = verify(offline)
            self.assertEqual((count, statuses), (10, {"VALUE": 6, "UNAVAILABLE": 4}))
            result_file = offline / "results.jsonl"
            result_file.write_bytes(b"\n".join(result_file.read_bytes().splitlines()[:-1]))
            with self.assertRaisesRegex(InputError, "RESULT_COUNT_MISMATCH"):
                verify(offline)

    def test_seven_source_values_and_unique_unknown_signatures(self):
        membership = dict(zip("abcdefgh", ["A", "B", "B", "C", "C", "C", "C", "C"]))
        graph = dict(available=True, valid=True, complete=True, count_mode="CALLSITE_TARGET_ENTITY",
                     positive_pairs=[["b", "c", 3], ["a", "b", 2], ["d", "b", 1]])
        ops = {oid: dict(id=oid, owner_id=owner, name=name, inventory_known=True, signature_known=False,
                         signature_evidence={"parameters": [{"name": "id", "type": None}], "returns": []})
               for oid, owner, name in [("x", "b", "getOrder"), ("y", "c", "setOrder")]}
        actual = hard_measure(ops, membership, graph, {"x": "B", "y": "B"})
        # Sizes 1,2,5. Only 5 passes the classic band; only 2 passes [8/6,24/6].
        # Intra = (1/4)/3; inter = (1/2 + 1/10)/6. Both calls target b.
        # B has name J=1/3; signature J=(1/3+1)/2 (distinct unknown type
        # positions, shared "id", two known empty returns). A and C contribute 1.
        expected = {"SM": -1/60, "Static_ICP": (2+log(2))/(3+log(6)), "IFN": 1/3,
                    "NED_5_20": 3/8, "NED_R": 6/8, "CHD": 7/9, "CHM_E": 8/9}
        from mono2micro_eval.measurement import measure
        evidence = dict(source_ids=list(membership), operations=ops, source_graph=graph)
        normalized = measure(evidence, dict(membership=membership, cover=False, method=False))
        self.assertEqual(normalized, actual)
        self.assertEqual(actual.keys(), expected.keys())
        for metric, value in expected.items():
            self.assertEqual(actual[metric]["status"], "VALUE")
            self.assertAlmostEqual(actual[metric]["value"], value, delta=1e-14)
        self.assertEqual(actual["CHM_E"]["support"]["unknown_operation_count"], 2)

    def test_five_repeat_display_and_eligible_denominators(self):
        base = dict(campaign="toy", arm="PetClinicC0", language="go", subject="toy", method="rldec",
                    effective_condition="toy", view="RLDec", projection_policy=None, policy_id="toy",
                    evidence_id="e", base_population_fingerprint="base", unit="FILE", metric="Static_ICP",
                    record_role="MAIN_OBLIGATION", scope_status="FULL", population_fingerprint="base",
                    coverage=1, K=2, U=None, F=None, context_id="full")
        rows = []
        for i, value in enumerate([0, 1, None, None, None]):
            rows.append(dict(base, logical_id=f"run-{i}", repeat_id=i, result_id=f"main-{i}",
                             status="VALUE" if value is not None else "UNAVAILABLE", value=value,
                             reason_code=None if i < 2 else "INCOMPLETE_SOURCE_ASSIGNMENT",
                             summary_eligible=i < 2, eligibility_reasons=[] if i < 2 else ["NON_NUMERIC_STATE"]))
        rows.append(dict(rows[2], result_id="diag-2", scope_status="PARTIAL", coverage=0.75,
                         population_fingerprint="subset", record_role="ASSIGNED_ONLY_DIAGNOSTIC",
                         value=0.5, status="VALUE", reason_code=None, eligibility_reasons=["DIAGNOSTIC_ONLY"]))
        result, = summary(list(reversed(rows)))
        # Display vector [0,1,1/2,null,null]; eligible vector [0,1].
        self.assertEqual((result["full_count"], result["partial_count"], result["other_count"]), (2, 1, 2))
        self.assertEqual([result[k] for k in ("n_defined", "mean", "median", "minimum", "maximum", "sample_sd")],
                         [3, 0.5, 0.5, 0, 1, 0.5])
        self.assertEqual(result["n_summary_eligible"], 2)
        self.assertAlmostEqual(result["eligible_statistics"]["sample_sd"], sqrt(1/2))
        third = result["repeats"][2]
        self.assertEqual((third["main_result_id"], third["display_result_id"]), ("main-2", "diag-2"))
