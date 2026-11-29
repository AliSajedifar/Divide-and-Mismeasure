"""Bounded 0.4.6 -> 0.4.8 carrier reuse, always followed by independent verification."""
import shutil
from pathlib import Path

import numpy as np

from .bindings import MEMBERS as OLD_MEMBERS
from .raw import check, identity, read_json

SELECTION_SHA256 = "c36fb5b2a15d3b5572ae620051deeb60e270cdd7a8b543f10e83414fdc262581"


def eligible_comparison(proof, subject):
    check(proof["subject"] == subject, "comparison subject")
    check(proof["request_counts"][0] == proof["request_counts"][1] == proof["mapped_request_count"], "incomplete request correspondence")
    check(set(proof["other_differences"]) <= {"analysis", "source_files", "build_units"}, "changed scientific native family")
    changes = proof["other_differences"].get("source_files", [])
    check(all(r["pointer"].endswith("/membership_id") for r in changes), "changed source bytes/roles/order")
    check(len({r["old"] for r in changes}) == len(changes) == len({r["new"] for r in changes}), "ambiguous source membership mapping")
    requests = proof["changed_requests"]
    if subject != "llemr":
        check(not requests and "build_units" not in proof["other_differences"], "unexpected changed request/provider")
    else:
        check(len(requests) == 2, "LLEMR exact changed import questions")
        for row in requests:
            old, new = row["old"], row["new"]
            check(old["site"] == new["site"] and new["site"]["span"] == [367, 378], "changed LLEMR anchor")
            check(old["question"] == new["question"] == "IMPORT_TARGET", "unapproved CALL/BASE change")
            check(old["cause"] == "NAMESPACE_PROVIDER_NO_SOURCE" and new["route"] == "DIRECT_SUBMODULE", "unapproved import delta")
    return subject != "llemr"


class Reuse:
    def __init__(self, raw, comparison_path, selection_path):
        check(raw.version == "048", "reuse version")
        self.subject = raw.subject
        self.proof = read_json(comparison_path)
        check(self.proof["new"]["identity"] == raw.binding["input_members"][f"subjects/{raw.subject}/semantic-bundle.json"], "changed successor dependency")
        check(self.proof["old"]["identity"] == OLD_MEMBERS[f"subjects/{raw.subject}/semantic-bundle.json"], "wrong predecessor dependency")
        check(identity(selection_path)["sha256"] == SELECTION_SHA256, "predecessor selection changed")
        self.same_interactions = eligible_comparison(self.proof, raw.subject)
        self.rows = {r["method"]: r for r in read_json(selection_path)["selected_packages"] if r["subject"] == raw.subject}
        self.copied = {}
        self.proof_binding = {"path": str(comparison_path.resolve()), **identity(comparison_path)}
        self.manifests = {}
        for method, row in self.rows.items():
            root = Path(row["path"])
            check(identity(root / "manifest.json") == row["manifest"], "old selected manifest changed")
            check(identity(root / "receipt.json") == row["receipt"], "old selected receipt changed")
            self.manifests[method] = read_json(root / "manifest.json")

    def member(self, method, name):
        path = Path(self.rows[method]["path"]) / name
        check(identity(path) == self.manifests[method][name], "changed retained carrier")
        return path

    def lexical(self):
        vocabulary = read_json(self.member("hierdec", "vocabulary.json"))
        matrix = np.load(self.member("hierdec", "semantic/class_tfidf.npy"), allow_pickle=False)
        return vocabulary, matrix

    def copy(self, method, name, root):
        allowed = {"vocabulary.json", "structural/class_calls.npy", "semantic/class_tfidf.npy", "class_tfidf.parquet", "class_word_count.parquet", "class_calls.parquet", "module_calls.parquet", "adjacency.npz"}
        if self.same_interactions:
            allowed.add("class_interactions.parquet")
        if name not in allowed:
            return False
        source = self.member(method, name)
        destination = root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        check(identity(destination) == self.manifests[method][name], "retained carrier copy changed")
        self.copied.setdefault(method, {})[name] = {"source": str(source), **self.manifests[method][name]}
        return True

    def record(self, method):
        return {"comparison": self.proof_binding, "copied_unchanged_carriers": self.copied.get(method, {}), "independent_receiving_reconstruction": True, "changed_values": ["class_interactions.parquet"] if method == "rldec" and not self.same_interactions else [], "other_members": "Regenerated against new context, request identities and source memberships. DCP source reconstruction retains its exact bound framework/configuration rules."}
