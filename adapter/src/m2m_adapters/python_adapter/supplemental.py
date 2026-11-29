"""Opt-in old-producer/current-verifier support for the selected 0.4.6 contracts."""

import time
from ..resources import DATA
from pathlib import Path

from ..core.producer_snapshot import ExactByteMap, authenticate, reference, verifier_identity
from ..core.serialization import write_json
from .contract import POLICY, TREATMENTS
from .custody import authenticate_context_binding, package_inventory
from .raw import canonical, check, identity, open_context, read_json, sha

SELECTOR_SHA256 = "c36fb5b2a15d3b5572ae620051deeb60e270cdd7a8b543f10e83414fdc262581"
RUNTIME_SHA256 = "a514abb1081de2b569453f9bc9ff3a394656ffea083d8fba080b6018c38756b4"


class OriginalPythonProducerEvidence:
    def __init__(self, mapping, historical_runtime):
        self.mapping = ExactByteMap(mapping)
        check(historical_runtime["sha256"] == RUNTIME_SHA256, "unsupported historical numerical runtime record")
        self.runtime_reference = historical_runtime
        self.runtime = read_json(self.mapping.resolve(historical_runtime))

    def authenticate(self, producer, method):
        catalog = read_json(DATA / "configs/python046-supported-producers-v1.json")
        digest = producer["digest"]
        check(
            digest == sha(canonical({k: v for k, v in producer.items() if k != "digest"})),
            "original producer digest differs",
        )
        check(digest in catalog, "unsupported original producer contract")
        check(
            catalog[digest]
            == {"method": method, "treatment": producer["treatment"], "policy_sha256": producer["policy_sha256"]},
            "original contract dispatch differs",
        )
        check(
            producer["policy_sha256"] == sha(canonical(POLICY)) and producer["treatment"] == TREATMENTS[method],
            "unsupported policy/treatment dispatch",
        )
        for name, record in producer["files"].items():
            self.mapping.resolve(
                {
                    "path": "python-producer:" + digest + "/" + name,
                    "bytes": record["byte_length"],
                    "sha256": record["sha256"],
                }
            )
        runtime = self.runtime
        check(
            producer["numerical_runtime"]
            == {
                "executable": runtime["executable"],
                "implementation": runtime["implementation"],
                "version": runtime["version"],
                "dependencies": {n: runtime["dependencies"][n] for n in ("numpy", "pyarrow", "pandas")},
            },
            "historical numerical runtime binding differs",
        )
        for name in ("executable", "base_executable"):
            check(
                identity(runtime[name]) == runtime[name + "_identity"], "historical numerical executable bytes changed"
            )
        # The original record contains dependency versions, not distribution file
        # hashes. Preserve that limit; actual current dependency bytes are separate.
        self.mapping.resolve(self.runtime_reference)


class SupplementalSession:
    """One authenticated subject and independent expected data, no writer collectors."""

    def __init__(self, context, selector, mapping, historical_runtime):
        from .verify import Expected

        check(selector["sha256"] == SELECTOR_SHA256, "unsupported selected Python reference")
        self.selector = selector
        self.cells = read_json(authenticate(selector))["selected_packages"]
        self.evidence = OriginalPythonProducerEvidence(mapping, historical_runtime)
        self.raw = open_context(context)
        self.expected = Expected(self.raw)
        self.verifier = verifier_identity()

    def verify(self, root, output):
        from .verify import verify_package

        root, output = Path(root).resolve(), Path(output).resolve()
        check(not output.is_relative_to(root) and not output.exists(), "supplemental output must be fresh and external")
        cell = next((c for c in self.cells if Path(c["path"]).resolve() == root), None)
        check(
            cell is not None and cell["subject"] == self.raw.subject,
            "package absent from authenticated subject selection",
        )
        for name in ("manifest", "receipt", "publication"):
            check(
                identity(root / (name + ".json")) == {k: cell[name][k] for k in ("byte_length", "sha256")},
                "original selected " + name + " changed",
            )
        producer = read_json(root / "implementation.json")
        check(producer["digest"] == cell["implementation_digest"], "selected producer differs")
        before = package_inventory(root)
        start = time.perf_counter()
        receipt = verify_package(root, self.raw, self.expected, original_producer_evidence=self.evidence)
        check(package_inventory(root) == before, "package changed during supplemental verification")
        self.evidence.authenticate(producer, cell["method"])
        result = {
            "format": "PYTHON046_SUPPLEMENTAL_VERIFICATION_V1",
            "status": "INDEPENDENT_ADAPTER_FIDELITY_VERIFIED",
            "subject": self.raw.subject,
            "method": cell["method"],
            "original_selector": self.selector,
            "original_package": str(root),
            "original_members": before,
            "original_receipt": reference(root / "receipt.json"),
            "original_receipt_content": receipt,
            "original_producer": producer,
            "source_mapping": self.evidence.mapping.reference,
            "historical_numerical_runtime": self.evidence.runtime_reference,
            "historical_runtime_limit": "Original numerical dependency versions were recorded without distribution file hashes; no retrospective dependency-byte equivalence claimed.",
            "current_verifier": self.verifier,
            "dispatch": {
                "method": cell["method"],
                "treatment": producer["treatment"],
                "original_digest": producer["digest"],
            },
            "native_binding": self.raw.binding,
            "fresh_observations": self.expected.observations(),
            "seconds": time.perf_counter() - start,
            "method_execution": False,
        }
        write_json(output, result)
        return result

    def finish(self):
        authenticate(self.selector)
        authenticate_context_binding(self.raw.binding)
        check(verifier_identity() == self.verifier, "current verifier/runtime changed during supplemental session")
        return {"status": "SUBJECT_CONTEXT_AND_VERIFIER_STABLE", "subject": self.raw.subject}
