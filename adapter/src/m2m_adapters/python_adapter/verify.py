"""Independent reconstruction from authenticated native records and original source.

Does not import writer/projection or reuse their units, tokens, admissions or arrays.
"""

import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import cast

import numpy as np
from numpy.typing import NDArray

from ..core.stopwords import stopword_bytes
from ..core.serialization import read_adjacency_npz, read_jsonl, read_parquet_matrix
from .bindings import KEYWORDS_314
from .versions import witness_ids
from .contract import ATOL, RTOL, consumer_contract
from .custody import implementation_identity, package_members
from .raw import canonical, check, identity, read_json, sha


def words(source):
    # Independently enumerate alphanumeric runs, then character boundaries.
    run = []
    result = []
    for ch in source + "\x00":
        if ch.isalnum():
            run.append(ch)
            continue
        if not run:
            continue
        cuts = [0]
        for i in range(1, len(run)):
            if (run[i].isupper() and (run[i - 1].islower() or run[i - 1].isdigit())) or (
                run[i - 1].isupper() and run[i].isupper() and i + 1 < len(run) and run[i + 1].islower()
            ):
                cuts.append(i)
        cuts.append(len(run))
        result.extend("".join(run[a:b]).lower() for a, b in zip(cuts, cuts[1:]))
        run = []
    return result


class Expected:
    def __init__(self, raw):
        self.raw = raw
        self.units = []
        self.operations = []
        for kind, dest in (("MODULE", self.units), ("EXECUTABLE", self.operations)):
            chosen = []
            for entity in raw.bundle["entities"]:
                f = raw.files[entity["file_id"]]
                if (
                    entity["kind"] == kind
                    and entity["availability"] == "AVAILABLE"
                    and f["role"] == "APPLICATION"
                    and f["parse_status"] == "PARSED"
                ):
                    chosen.append(entity)
            chosen.sort(
                key=lambda e: (
                    raw.files[e["file_id"]]["path"].encode("utf-8"),
                    *((e["span"][0], e["span"][1]) if kind == "EXECUTABLE" else ()),
                    e["id"].encode("utf-8"),
                )
            )
            for i, e in enumerate(chosen):
                f = raw.files[e["file_id"]]
                dest.append(
                    {
                        "id": e["id"],
                        "alias": "u" + str(i).zfill(6),
                        "ordinal": i,
                        "kind": kind,
                        "native_kind": e["native_kind"],
                        "name": e["name"],
                        "file_id": f["id"],
                        "path": f["path"],
                        "role": f["role"],
                        "origin": f["origin"],
                        "source_sha256": f["sha256"],
                        "span": e["span"],
                        "owner_id": e.get("owner_id"),
                    }
                )
        by_file = {r["file_id"]: r["id"] for r in self.units}
        index = {r["id"]: i for i, r in enumerate(self.units)}
        ops = {r["id"] for r in self.operations}
        self.ledger = []
        edges = {}
        self.op_occurrences = []
        for n, r in enumerate(raw.bundle["relations"]):
            s = r["site"]
            src = by_file.get(s["file_id"])
            dst = None
            op = None
            if src is None:
                result = "SOURCE_ROLE_CONTEXT_ONLY"
            elif not (
                r["status"] == "RESOLVED_LOCAL"
                and r["completeness"] == "COMPLETE_WITHIN_CONTEXT"
                and r["unknown_remainder"] is False
            ):
                result = "NON_STRONG_RETAINED"
            elif not (
                r["type_purpose"] == "RUNTIME" and r["guard"] in {"RUNTIME_BRANCH", "CONDITIONAL", "UNCONDITIONAL"}
            ):
                result = "PURPOSE_OR_GUARD_CONTEXT_ONLY"
            else:
                resolved = raw.refs[r["target"]["id"]]
                if resolved.get("file_id") not in by_file:
                    result = "TARGET_ROLE_CONTEXT_ONLY"
                elif r["question"] == "IMPORT_TARGET" and (
                    r["route_complete"] is not True or r["route"] not in {"DIRECT_SUBMODULE", "PROVIDER"}
                ):
                    result = "IMPORT_ROUTE_CONTEXT_ONLY"
                else:
                    dst = by_file[resolved["file_id"]]
                    result = "SELF" if dst == src else "INTER_MODULE"
                    if r["question"] in ("CALLABLE_DECLARATION", "BASE_DECLARATION", "IMPORT_TARGET"):
                        key = (r["question"], s["id"], src, dst)
                        edges.setdefault(key, []).append(r["id"])
            if r["question"] == "CALLABLE_DECLARATION":
                op = result
                if dst is not None:
                    if s["evaluation_owner_id"] not in ops:
                        op = "EVALUATION_OWNER_NOT_EXECUTABLE"
                    elif r["target"]["id"] not in ops:
                        op = "CONSTRUCTOR_TYPE_TARGET_NO_INVENTED_OPERATION"
                    else:
                        a, b = s["evaluation_owner_id"], r["target"]["id"]
                        op = "OPERATION_SELF" if a == b else "OPERATION_EDGE"
                        self.op_occurrences.append(
                            {
                                "request_id": r["id"],
                                "site_id": s["id"],
                                "source": a,
                                "target": b,
                                "lexical_owner_id": s["owner_id"],
                                "evaluation_role": s["evaluation_role"],
                                "file_id": s["file_id"],
                                "self": a == b,
                            }
                        )
            self.ledger.append(
                {
                    "pointer": "/relations/" + str(n),
                    "request_id": r["id"],
                    "site_id": s["id"],
                    "question": r["question"],
                    "subrole": r["subrole"],
                    "native_record_sha256": sha(canonical(r)),
                    "source_role": raw.files[s["file_id"]]["role"],
                    "owner_id": s["owner_id"],
                    "evaluation_owner_id": s["evaluation_owner_id"],
                    "evaluation_role": s["evaluation_role"],
                    "status": r["status"],
                    "completeness": r["completeness"],
                    "unknown_remainder": r["unknown_remainder"],
                    "target": r.get("target"),
                    "candidates": r["candidates"],
                    "cause": r["cause"],
                    "guard": r["guard"],
                    "type_purpose": r["type_purpose"],
                    "route": r["route"],
                    "route_complete": r["route_complete"],
                    "disposition": result,
                    "operation_disposition": op,
                }
            )
        self.contributions = [
            {"question": k[0], "site_id": k[1], "source": k[2], "target": k[3], "request_ids": v}
            for k, v in sorted(edges.items())
        ]
        size = len(self.units)
        self.layers = {
            q: np.zeros((size, size), dtype="<f8")
            for q in ("CALLABLE_DECLARATION", "BASE_DECLARATION", "IMPORT_TARGET")
        }
        for q, site, a, b in edges:
            self.layers[q][index[a], index[b]] += 1
        self.calls = self.layers["CALLABLE_DECLARATION"]
        self.interactions = self.calls + self.layers["BASE_DECLARATION"] + self.layers["IMPORT_TARGET"]
        excluded = {
            line.strip()
            for line in stopword_bytes().decode("utf-8").splitlines()
            if line.strip() and not line.startswith("#")
        }
        excluded.update(k.lower() for k in KEYWORDS_314)
        self.counts = []
        for u in self.units:
            self.counts.append(Counter(w for w in words(raw.source[u["file_id"]].decode("utf-8")) if w not in excluded))
        vocab = sorted({t for c in self.counts for t in c}, key=lambda s: s.encode("utf-8"))
        vi = {s: i for i, s in enumerate(vocab)}
        df = [sum(term in c for c in self.counts) for term in vocab]
        idf = [math.log((1 + size) / (1 + d)) + 1 for d in df]
        self.vectors = np.zeros((size, len(vocab)), dtype="<f8")
        for i, counts in enumerate(self.counts):
            values = {vi[t]: n * idf[vi[t]] for t, n in counts.items()}
            norm = math.sqrt(math.fsum(v * v for v in values.values()))
            for j, v in values.items():
                self.vectors[i, j] = v / norm
        keep = [i for i, d in enumerate(df) if d <= size // 2]
        self.vocabulary = {
            "terms": vocab,
            "document_frequencies": df,
            "idf": idf,
            "document_count": size,
            "raw_token_counts": [
                {"id": u["id"], "counts": dict(sorted(c.items()))} for u, c in zip(self.units, self.counts, strict=True)
            ],
            "rldec_retained_columns": keep,
        }

    @property
    def semantic(self) -> NDArray[np.float64]:
        # Reconstruct independently on demand; vectors/DF can be changed by tests.
        frequencies = cast(list[int], self.vocabulary["document_frequencies"])
        keep = [i for i, d in enumerate(frequencies) if d <= len(self.units) // 2]
        filtered = self.vectors[:, keep]
        return cast(NDArray[np.float64], filtered.dot(filtered.T))

    def documents(self, operations=False):
        result = []
        for u in self.operations if operations else self.units:
            raw = self.raw.source[u["file_id"]]
            interval = u["span"] if operations else [0, len(raw)]
            part = raw[interval[0] : interval[1]]
            result.append(
                {
                    "id": u["id"],
                    "alias": u["alias"],
                    "file_id": u["file_id"],
                    "path": u["path"],
                    "span": interval,
                    "byte_length": len(part),
                    "sha256": sha(part),
                    "content": part.decode("utf-8"),
                    "empty": not part,
                }
            )
        return result

    def adjacency(self):
        ix = {u["id"]: i for i, u in enumerate(self.operations)}
        a = np.zeros((len(ix), len(ix)), dtype="<f8")
        for row in self.op_occurrences:
            if row["source"] != row["target"]:
                i, j = ix[row["source"]], ix[row["target"]]
                a[i, j] = 1
                a[j, i] = 1
        return a

    def observations(self):
        raw = self.raw
        size = len(self.units)
        strata = Counter((r["question"], r["source_role"], r["status"], r["disposition"]) for r in self.ledger)
        denominator = sum(
            row["question"] == "CALLABLE_DECLARATION" and row["source_role"] == "APPLICATION" for row in self.ledger
        )
        channels = {}
        for q, array in self.layers.items():
            nonself = {(i, j) for i, j in zip(*np.nonzero(array)) if i != j}
            incident = {v for p in nonself for v in p}
            channels[q] = {
                "contributions": int(array.sum()),
                "self_contributions": int(array.diagonal().sum()),
                "directed_pairs_including_self": int(np.count_nonzero(array)),
                "nonself_pairs": len(nonself),
                "incident_modules_nonself": len(incident),
                "density_including_self": float(np.count_nonzero(array) / (size**2)) if size else None,
                "density_denominator": size**2,
            }
        intervals = defaultdict(list)
        total = 0
        union = 0
        for u in self.operations:
            intervals[u["file_id"]].append(u["span"])
            total += u["span"][1] - u["span"][0]
        for spans in intervals.values():
            merged = []
            for a, b in sorted(spans):
                if merged and a <= merged[-1][1]:
                    merged[-1][1] = max(b, merged[-1][1])
                else:
                    merged.append([a, b])
            union += sum(b - a for a, b in merged)
        pairs = {(o["source"], o["target"]) for o in self.op_occurrences}
        undirected = {frozenset(p) for p in pairs if p[0] != p[1]}
        incident = {v for p in undirected for v in p}
        return {
            "subject": raw.subject,
            "commit": raw.git["commit"],
            "scope": "DEGRADED",
            "engineering_disposition": "READY_WITH_LIMITS",
            "scientific_disposition": "ADDITIONAL_MEASUREMENT_NEEDED",
            "modules": size,
            "operations": len(self.operations),
            "empty_module_documents": sum(not raw.source[u["file_id"]] for u in self.units),
            "files_by_original_role": dict(sorted(Counter(f["role"] for f in raw.files.values()).items())),
            "requests": len(self.ledger),
            "request_strata": [
                {"question": q, "source_role": s, "status": t, "disposition": d, "count": n}
                for (q, s, t, d), n in sorted(strata.items())
            ],
            "call_admission": {
                "application_source_sites": denominator,
                "admitted_static_sites": int(self.calls.sum()),
                "fraction": int(self.calls.sum()) / denominator if denominator else None,
                "meaning": "static admission; not precision/recall, runtime coverage or false-result fraction",
            },
            "channels": channels,
            "vocabulary_terms": len(self.vocabulary["terms"]),
            "raw_token_population": sum(sum(c.values()) for c in self.counts),
            "model_recognition": dict(
                sorted(
                    Counter(r["framework"]["recognition"] for r in raw.bundle["relations"] if "framework" in r).items()
                )
            ),
            "operation_dispositions": dict(
                sorted(
                    Counter(
                        r["operation_disposition"] for r in self.ledger if r["operation_disposition"] is not None
                    ).items()
                )
            ),
            "magnet": {
                "directed_occurrences": len(self.op_occurrences),
                "directed_pairs": len(pairs),
                "undirected_nonself_pairs": len(undirected),
                "isolates": len(self.operations) - len(incident),
                "span_bytes": total,
                "span_union_bytes": union,
                "repeated_byte_positions": total - union,
            },
            "runtime_call_population": None,
            "true_model_relationship_population": None,
            "essential_channel_adequacy": None,
            "method_execution": False,
        }


def verify_package(root, raw, expected=None, published=True, *, original_producer_evidence=None):
    root = Path(root)
    expected = expected or Expected(raw)
    meta = read_json(root / "input-contract.json")
    method = meta["method"]
    check(meta == consumer_contract(method), "consumer/terminal contract changed")
    check(read_json(root / "native-input-binding.json") == raw.binding, "native input identity")
    producer = read_json(root / "implementation.json")
    if original_producer_evidence is None:
        check(producer == implementation_identity(method), "scientific implementation/configuration identity changed")
    else:
        from .supplemental import OriginalPythonProducerEvidence

        check(
            published and isinstance(original_producer_evidence, OriginalPythonProducerEvidence),
            "supplemental evidence is for published packages only",
        )
        original_producer_evidence.authenticate(producer, method)
    check(
        read_json(root / "observations.json") == expected.observations(), "independent observations/loss denominators"
    )
    units = expected.operations if method == "magnet" else expected.units

    def rows(name, target):
        check(list(read_jsonl(root / name)) == list(target), "independent record mismatch: " + name)

    rows("unit-map.jsonl", units)
    rows("request-dispositions.jsonl", expected.ledger)
    rows("relation-contributions.jsonl", expected.contributions)
    custody = [{k: v for k, v in f.items() if k != "bytes_base64"} for f in raw.bundle["source_files"]]
    rows("source-custody.jsonl", custody)
    docs = expected.documents(method == "magnet")
    rows("source-documents.jsonl", docs)
    witnesses = []
    for i, r in enumerate(raw.bundle["relations"]):
        if r["id"] in witness_ids(raw):
            witnesses.append({"pointer": f"/relations/{i}", "record": r, "disposition": expected.ledger[i]})
    rows("uncertainty-witnesses.jsonl", witnesses)
    labels = [u["alias"] for u in expected.units]

    def numeric(name, target, columns=None, integral=False):
        if name.endswith(".parquet"):
            actual, rr, cc = read_parquet_matrix(root / name)
            check(rr == labels and cc == (columns if columns is not None else labels), "matrix axes: " + name)
        else:
            actual = np.load(root / name, allow_pickle=False)
        check(
            actual.dtype == np.dtype("<f8") and actual.shape == target.shape and np.isfinite(actual).all(),
            "matrix dtype/shape/finite: " + name,
        )
        check(
            np.array_equal(actual, target) if integral else np.allclose(actual, target, atol=ATOL, rtol=RTOL),
            "independent numeric values: " + name,
        )

    if method in ("rldec", "msextractor", "hierdec"):
        v = read_json(root / "vocabulary.json")
        idf = v.pop("idf")
        want = dict(expected.vocabulary)
        expected_idf = want.pop("idf")
        check(v == want and np.allclose(idf, expected_idf, atol=ATOL, rtol=RTOL), "independent vocabulary/TF/df/N/idf")
        if method == "hierdec":
            numeric("structural/class_calls.npy", expected.calls, integral=True)
            numeric("semantic/class_tfidf.npy", expected.vectors)
            check(
                read_json(root / "structural/class_names.json")
                == labels
                == read_json(root / "semantic/class_names.json"),
                "HierDec axes",
            )
            check(
                read_json(root / "hierdec-input.json")
                == {
                    "granularity": "MODULE",
                    "structural": "structural/class_calls.npy",
                    "semantic": "semantic/class_tfidf.npy",
                    "clustering": {"atoms": labels},
                },
                "HierDec descriptor",
            )
        else:
            numeric("class_tfidf.parquet", expected.vectors, expected.vocabulary["terms"])
            if method == "rldec":
                numeric("class_interactions.parquet", expected.interactions, integral=True)
                numeric("class_word_count.parquet", expected.semantic)
            else:
                numeric("class_calls.parquet", expected.calls, integral=True)
    elif method == "mo2om":
        numeric("module_calls.parquet", expected.calls, integral=True)
        rows("call-occurrences.jsonl", (c for c in expected.contributions if c["question"] == "CALLABLE_DECLARATION"))
    elif method == "monoembed":
        check(
            read_json(root / f"analysis/{raw.subject}/typeData.json")
            == [{"serviceName": "NO_NAME_FOUND_0", "fullName": d["alias"], "content": d["content"]} for d in docs],
            "MonoEmbed content/order/sentinel",
        )
    elif method == "magnet":
        import csv

        with (root / "nodes.csv").open(newline="", encoding="utf-8") as f:
            actual = list(csv.DictReader(f))
        check(
            actual
            == [
                {"id": u["id"], "alias": u["alias"], "file_id": u["file_id"], "owner_id": u["owner_id"] or ""}
                for u in units
            ],
            "MAGNET node axes",
        )
        rows("occurrences.jsonl", expected.op_occurrences)
        a = read_adjacency_npz(root / "adjacency.npz")
        check(np.array_equal(a, expected.adjacency()), "MAGNET independent adjacency/contributors/self")
    elif method == "data-centric":
        from .dcp_verify import verify_dcp

        verify_dcp(root, raw, expected)
    else:
        raise ValueError("unknown method")
    manifest = read_json(root / "manifest.json")
    check(manifest == package_members(root), "artifact membership/hash/size")
    common = {
        "input-contract.json",
        "native-input-binding.json",
        "implementation.json",
        "observations.json",
        "unit-map.jsonl",
        "source-documents.jsonl",
        "source-custody.jsonl",
        "request-dispositions.jsonl",
        "relation-contributions.jsonl",
        "uncertainty-witnesses.jsonl",
    }
    extra = {
        "rldec": {"class_tfidf.parquet", "class_interactions.parquet", "class_word_count.parquet", "vocabulary.json"},
        "msextractor": {"class_calls.parquet", "class_tfidf.parquet", "vocabulary.json"},
        "hierdec": {
            "structural/class_calls.npy",
            "structural/class_names.json",
            "semantic/class_tfidf.npy",
            "semantic/class_names.json",
            "hierdec-input.json",
            "vocabulary.json",
        },
        "magnet": {"nodes.csv", "occurrences.jsonl", "adjacency.npz"},
        "mo2om": {"module_calls.parquet", "call-occurrences.jsonl"},
        "monoembed": {f"analysis/{raw.subject}/typeData.json"},
        "data-centric": {
            "data.json",
            "relationships.json",
            "schema-evidence.json",
            "table-order.json",
            "file-ownership.json",
            "source-structure-reference.json",
            "dcp-binding.json",
        },
    }
    check(set(manifest) == common | extra[method], "required scientific membership")
    receipt = {
        "status": "INDEPENDENT_ADAPTER_FIDELITY_VERIFIED",
        "method": method,
        "subject": raw.subject,
        "manifest_sha256": identity(root / "manifest.json")["sha256"],
        "implementation_digest": producer["digest"],
        "context_sha256": raw.binding["context_sha256"] if raw.binding else None,
        "unit_count": len(units),
        "artifact_count": len(manifest),
        "method_execution": False,
        "scientific_accuracy": "NOT_ESTABLISHED",
        "consumer_readiness": "REQUIRES_DECLARED_BRIDGE",
    }
    if published:
        check(read_json(root / "receipt.json") == receipt, "resealed false receipt/terminal claim")
        pub = read_json(root / "publication.json")
        check(
            pub
            == {
                "status": "PUBLISHED_ADAPTED_INPUT",
                "method": method,
                "subject": raw.subject,
                "manifest_sha256": receipt["manifest_sha256"],
                "receipt_sha256": identity(root / "receipt.json")["sha256"],
            },
            "publication terminal",
        )
        check(
            {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
            == set(manifest) | {"manifest.json", "receipt.json", "publication.json"},
            "unexpected publication files",
        )
    return receipt
