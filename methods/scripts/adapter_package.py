"""Read a sealed Java R10 Adapter package and reserve isolated ordinary run directories."""
import argparse
import hashlib
import json
from pathlib import Path
import re

METHODS = Path(__file__).resolve().parents[1]
RUNS = METHODS / "runs"
TREATMENTS = {
    "data-centric": "DCP_PARSER_EXPLICIT_ORM_TABLE_DOCUMENT_RELATIONSHIP_LOSS_FEASIBILITY_V1",
    "hierdec": "HIERDEC_CURR_STATIC_CLASS_PARSER_ADAPTED_V1",
    "msextractor": "MSEX_CURR_CLASS_PARSER_ADAPTED_V1",
    "rldec": "RLDEC_CURR_COMBSEQ_PARSER_ADAPTED_V1",
    "mo2om": "MO2OM_CURR_GOVSRC_PARSER_ADAPTED_V2",
    "magnet": "MAGNET_PARSER_FRDG_STATIC_ABLATION_V1",
    "monoembed": "MONOEMBED_340K_AP_PARSERDOC_ADAPTED_V1",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def contained(root, name):
    path = (root / name).resolve()
    require(not Path(name).is_absolute() and path.is_relative_to(root), f"Invalid package path: {name}")
    return path


def safe_subject(name):
    require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
            and not Path(name).is_reserved() and not name.endswith("."), "Invalid subject identifier")
    return name


class Package:
    def __init__(self, path, method):
        self.root = path.resolve(strict=True)
        self.members = {}
        for line in (self.root / "package-checksums.sha256").read_text().splitlines():
            digest, name = line.split(maxsplit=1)
            name = name.lstrip("*")
            require(name not in self.members and sha(contained(self.root, name)) == digest,
                    f"Duplicate or changed Adapter member: {name}")
            self.members[name] = digest
        self.manifest = read(self.member("run-manifest.json"))
        m = self.manifest
        require((m["method"], m["schema_version"], m["treatment_id"], m["terminal"]) ==
                (method, "m2m-adapter-run-v3", TREATMENTS[method], "EMITTED_EXPLICIT_ADAPTED_INPUT"),
                f"Expected an emitted {method} Java R10 {TREATMENTS[method]} package")
        self.subject = safe_subject(m["subject"]["subject_id"])
        self.order = read(self.member("entity-order-manifest.json"))
        require(m["treatment_version"] == ("2.0.0" if method == "mo2om" else "1.0.0")
                and self.order["subject_id"] == self.subject
                and self.order["entity_kind"] == ("EXECUTABLE" if method == "magnet" else "TYPE"),
                "Unsupported treatment version, subject or unit kind")
        rows = self.order["entries"]
        require(self.order["schema_version"] == "m2m-entity-order-manifest-v1" and rows and
                [r["ordinal"] for r in rows] == list(range(len(rows))), "Invalid entity order")
        self.names = [r["native_alias"] for r in rows]
        ids = [r["canonical_id"] for r in rows]
        require(all(ids) and len(set(ids)) == len(ids), "Duplicate or empty canonical identifier")

    def member(self, name):
        require(name in self.members, f"Missing sealed member: {name}")
        return contained(self.root, name)


def arguments(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("action", choices=["run", "check"])
    p.add_argument("--package", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    return p


def destination(path, create, inputs, *other_inputs):
    out = path.resolve()
    internal_run = RUNS.resolve() == RUNS and RUNS in out.parents
    require(internal_run or (not out.is_relative_to(METHODS.parent) and not METHODS.parent.is_relative_to(out)),
            f"Choose a directory outside the checkout or a directory below {RUNS}")
    for source in (inputs, *other_inputs):
        source = source.resolve()
        require(not out.is_relative_to(source) and not source.is_relative_to(out),
                "Input and output directories must be separate")
    if create:
        out.mkdir(parents=True, exist_ok=False)
    else:
        require(out.is_dir(), f"No run directory at {out}")
    return out


def invocation(package, out, config):
    save(out / "invocation.json", {"package": str(package.root), "adapter_run": package.manifest["run_id"],
                                   "package_sha256": sha(package.root / "package-checksums.sha256"),
                                   "subject": package.subject, "settings": config})


def check_invocation(package, out):
    record = read(out / "invocation.json")
    require(record["adapter_run"] == package.manifest["run_id"] and
            record["package_sha256"] == sha(package.root / "package-checksums.sha256"),
            "Input differs from the recorded invocation")
    return record["settings"]
