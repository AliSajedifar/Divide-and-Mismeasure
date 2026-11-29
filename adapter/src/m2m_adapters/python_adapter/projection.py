"""Writer-side Python policy; the verifier does not import this module."""

from collections import Counter, defaultdict

import numpy as np
from numpy.typing import NDArray

from ..core.stopwords import english_stopwords
from ..core.text import build_tfidf, identifier_components, rldec_similarity
from .bindings import KEYWORDS_314
from .raw import canonical, sha


def unit(raw, entity, ordinal):
    f = raw.files[entity["file_id"]]
    return {
        "id": entity["id"],
        "alias": f"u{ordinal:06d}",
        "ordinal": ordinal,
        "kind": entity["kind"],
        "native_kind": entity["native_kind"],
        "name": entity["name"],
        "file_id": f["id"],
        "path": f["path"],
        "role": f["role"],
        "origin": f["origin"],
        "source_sha256": f["sha256"],
        "span": entity["span"],
        "owner_id": entity.get("owner_id"),
    }


class Projection:
    def __init__(self, raw, retained_lexical=None):
        self.raw = raw
        eligible = {f["id"] for f in raw.files.values() if f["role"] == "APPLICATION" and f["parse_status"] == "PARSED"}
        entities = [e for e in raw.entities.values() if e["availability"] == "AVAILABLE" and e["file_id"] in eligible]
        self.units = [
            unit(raw, e, i)
            for i, e in enumerate(
                sorted(
                    (e for e in entities if e["kind"] == "MODULE"),
                    key=lambda e: (raw.files[e["file_id"]]["path"].encode(), e["id"].encode()),
                )
            )
        ]
        self.operations = [
            unit(raw, e, i)
            for i, e in enumerate(
                sorted(
                    (e for e in entities if e["kind"] == "EXECUTABLE"),
                    key=lambda e: (raw.files[e["file_id"]]["path"].encode(), *e["span"], e["id"].encode()),
                )
            )
        ]
        self.module_by_file = {u["file_id"]: u for u in self.units}
        self.operation_ids = {u["id"] for u in self.operations}
        self.ledger = []
        grouped = defaultdict(list)
        self.op_occurrences = []
        for pointer, r in enumerate(raw.bundle["relations"]):
            site = r["site"]
            source = self.module_by_file.get(site["file_id"])
            target = None
            if source is None:
                disposition = "SOURCE_ROLE_CONTEXT_ONLY"
            elif (
                r["status"] != "RESOLVED_LOCAL"
                or r["completeness"] != "COMPLETE_WITHIN_CONTEXT"
                or r["unknown_remainder"]
            ):
                disposition = "NON_STRONG_RETAINED"
            elif r["type_purpose"] != "RUNTIME" or r["guard"] not in ("UNCONDITIONAL", "CONDITIONAL", "RUNTIME_BRANCH"):
                disposition = "PURPOSE_OR_GUARD_CONTEXT_ONLY"
            elif raw.refs[r["target"]["id"]].get("file_id") not in self.module_by_file:
                disposition = "TARGET_ROLE_CONTEXT_ONLY"
            elif r["question"] == "IMPORT_TARGET" and (
                not r["route_complete"] or r["route"] not in ("PROVIDER", "DIRECT_SUBMODULE")
            ):
                disposition = "IMPORT_ROUTE_CONTEXT_ONLY"
            else:
                target = self.module_by_file[raw.refs[r["target"]["id"]]["file_id"]]
                disposition = "SELF" if source["id"] == target["id"] else "INTER_MODULE"
                if r["question"] in ("CALLABLE_DECLARATION", "BASE_DECLARATION", "IMPORT_TARGET"):
                    grouped[(r["question"], site["id"], source["id"], target["id"])].append(r["id"])
            operation_disposition = None
            if r["question"] == "CALLABLE_DECLARATION":
                operation_disposition = disposition
                if target is not None:
                    if site["evaluation_owner_id"] not in self.operation_ids:
                        operation_disposition = "EVALUATION_OWNER_NOT_EXECUTABLE"
                    elif r["target"]["id"] not in self.operation_ids:
                        operation_disposition = "CONSTRUCTOR_TYPE_TARGET_NO_INVENTED_OPERATION"
                    else:
                        op_source, op_target = site["evaluation_owner_id"], r["target"]["id"]
                        operation_disposition = "OPERATION_SELF" if op_source == op_target else "OPERATION_EDGE"
                        self.op_occurrences.append(
                            {
                                "request_id": r["id"],
                                "site_id": site["id"],
                                "source": op_source,
                                "target": op_target,
                                "lexical_owner_id": site["owner_id"],
                                "evaluation_role": site["evaluation_role"],
                                "file_id": site["file_id"],
                                "self": op_source == op_target,
                            }
                        )
            self.ledger.append(
                {
                    "pointer": f"/relations/{pointer}",
                    "request_id": r["id"],
                    "site_id": site["id"],
                    "question": r["question"],
                    "subrole": r["subrole"],
                    "native_record_sha256": sha(canonical(r)),
                    "source_role": raw.files[site["file_id"]]["role"],
                    "owner_id": site["owner_id"],
                    "evaluation_owner_id": site["evaluation_owner_id"],
                    "evaluation_role": site["evaluation_role"],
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
                    "disposition": disposition,
                    "operation_disposition": operation_disposition,
                }
            )
        self.contributions = [
            {"question": q, "site_id": site, "source": s, "target": t, "request_ids": ids}
            for (q, site, s, t), ids in sorted(grouped.items())
        ]
        n = len(self.units)
        axis = {u["id"]: u["ordinal"] for u in self.units}
        self.layers = {
            q: np.zeros((n, n), dtype=np.float64) for q in ("CALLABLE_DECLARATION", "BASE_DECLARATION", "IMPORT_TARGET")
        }
        for row in self.contributions:
            self.layers[row["question"]][axis[row["source"]], axis[row["target"]]] += 1
        self.calls = self.layers["CALLABLE_DECLARATION"]
        self.interactions = sum(self.layers.values())
        if retained_lexical is not None:
            # Accepted only by the versioned successor route after complete native
            # dependency comparison. The receiving verifier reconstructs independently.
            from types import SimpleNamespace

            vocabulary, matrix = retained_lexical
            self.vocabulary = vocabulary
            self.counts = {r["id"]: Counter(r["counts"]) for r in vocabulary["raw_token_counts"]}
            self.tfidf = SimpleNamespace(
                matrix=matrix, vocabulary=vocabulary["terms"],
                document_frequencies=vocabulary["document_frequencies"],
                inverse_document_frequencies=vocabulary["idf"],
            )
            return
        excluded = english_stopwords() | {k.lower() for k in KEYWORDS_314}
        self.counts = {
            u["id"]: Counter(
                t.lower()
                for t in identifier_components(raw.source[u["file_id"]].decode("utf-8"))
                if t.lower() not in excluded
            )
            for u in self.units
        }
        self.tfidf = build_tfidf([u["id"] for u in self.units], {}, token_counts_by_id=self.counts)
        self.vocabulary = {
            "terms": list(self.tfidf.vocabulary),
            "document_frequencies": list(self.tfidf.document_frequencies),
            "idf": list(self.tfidf.inverse_document_frequencies),
            "document_count": n,
            "raw_token_counts": [
                {"id": u["id"], "counts": dict(sorted(self.counts[u["id"]].items()))} for u in self.units
            ],
            "rldec_retained_columns": [i for i, df in enumerate(self.tfidf.document_frequencies) if df <= n // 2],
        }

    @property
    def semantic(self) -> NDArray[np.float64]:
        # RLDec alone consumes this product. Do not cache mutable TF-IDF state.
        return rldec_similarity(self.tfidf)

    def documents(self, operations=False):
        for u in self.operations if operations else self.units:
            data = self.raw.source[u["file_id"]]
            span = u["span"] if operations else [0, len(data)]
            data = data[span[0] : span[1]]
            yield {
                "id": u["id"],
                "alias": u["alias"],
                "file_id": u["file_id"],
                "path": u["path"],
                "span": span,
                "byte_length": len(data),
                "sha256": sha(data),
                "content": data.decode("utf-8"),
                "empty": len(data) == 0,
            }

    def adjacency(self):
        axis = {u["id"]: i for i, u in enumerate(self.operations)}
        a = np.zeros((len(axis), len(axis)), dtype=np.float64)
        for r in self.op_occurrences:
            i, j = axis[r["source"]], axis[r["target"]]
            if i != j:
                a[i, j] = a[j, i] = 1.0
        return a

    def observations(self):
        raw = self.raw
        n = len(self.units)
        strata = Counter((r["question"], r["source_role"], r["status"], r["disposition"]) for r in self.ledger)
        app_calls = sum(
            r["question"] == "CALLABLE_DECLARATION" and r["source_role"] == "APPLICATION" for r in self.ledger
        )
        c_count = int(self.calls.sum())
        channels = {}
        for q, a in self.layers.items():
            diag = int(np.trace(a))
            off = a.copy()
            np.fill_diagonal(off, 0)
            channels[q] = {
                "contributions": int(a.sum()),
                "self_contributions": diag,
                "directed_pairs_including_self": int(np.count_nonzero(a)),
                "nonself_pairs": int(np.count_nonzero(off)),
                "incident_modules_nonself": int(np.count_nonzero(np.any(off, axis=0) | np.any(off, axis=1))),
                "density_including_self": float(np.count_nonzero(a) / (n * n)) if n else None,
                "density_denominator": n * n,
            }
        spans = defaultdict(list)
        for u in self.operations:
            spans[u["file_id"]].append(u["span"])
        total = union = 0
        for ranges in spans.values():
            end = 0
            for a, b in sorted(ranges):
                total += b - a
                union += max(0, b - max(a, end))
                end = max(end, b)
        op_pairs = {(r["source"], r["target"]) for r in self.op_occurrences}
        undirected = {tuple(sorted(p)) for p in op_pairs if p[0] != p[1]}
        return {
            "subject": raw.subject,
            "commit": raw.git["commit"],
            "scope": "DEGRADED",
            "engineering_disposition": "READY_WITH_LIMITS",
            "scientific_disposition": "ADDITIONAL_MEASUREMENT_NEEDED",
            "modules": n,
            "operations": len(self.operations),
            "empty_module_documents": sum(not raw.source[u["file_id"]] for u in self.units),
            "files_by_original_role": dict(sorted(Counter(f["role"] for f in raw.files.values()).items())),
            "requests": len(self.ledger),
            "request_strata": [
                {"question": q, "source_role": role, "status": status, "disposition": d, "count": count}
                for (q, role, status, d), count in sorted(strata.items())
            ],
            "call_admission": {
                "application_source_sites": app_calls,
                "admitted_static_sites": c_count,
                "fraction": c_count / app_calls if app_calls else None,
                "meaning": "static admission; not precision/recall, runtime coverage or false-result fraction",
            },
            "channels": channels,
            "vocabulary_terms": len(self.tfidf.vocabulary),
            "raw_token_population": sum(sum(x.values()) for x in self.counts.values()),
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
                "directed_pairs": len(op_pairs),
                "undirected_nonself_pairs": len(undirected),
                "isolates": len(self.operations) - len({x for p in undirected for x in p}),
                "span_bytes": total,
                "span_union_bytes": union,
                "repeated_byte_positions": total - union,
            },
            "runtime_call_population": None,
            "true_model_relationship_population": None,
            "essential_channel_adequacy": None,
            "method_execution": False,
        }
