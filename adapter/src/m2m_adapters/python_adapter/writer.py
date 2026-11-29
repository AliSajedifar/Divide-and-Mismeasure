"""Serialize and publish only independently checked adapted inputs."""

import uuid
from pathlib import Path

from ..core.serialization import write_adjacency_npz, write_csv, write_json, write_jsonl, write_npy, write_parquet
from .versions import witness_ids
from .contract import consumer_contract
from .custody import final_publication_check, implementation_identity, package_members, publication_dependencies
from .raw import check, identity


def write_payload(root, projection, method, dcp_binding=None, reuse=None):
    raw = projection.raw
    def emit(name, produce):
        if reuse is None or not reuse.copy(method, name, root):
            produce()
    write_json(root / "input-contract.json", consumer_contract(method))
    write_json(root / "native-input-binding.json", raw.binding)
    write_json(root / "implementation.json", implementation_identity(method))
    write_json(root / "observations.json", projection.observations())
    units = projection.operations if method == "magnet" else projection.units
    write_jsonl(root / "unit-map.jsonl", units)
    write_jsonl(root / "source-documents.jsonl", projection.documents(method == "magnet"))
    write_jsonl(
        root / "source-custody.jsonl",
        ({k: v for k, v in f.items() if k != "bytes_base64"} for f in raw.bundle["source_files"]),
    )
    write_jsonl(root / "request-dispositions.jsonl", projection.ledger)
    write_jsonl(root / "relation-contributions.jsonl", projection.contributions)
    witnesses = []
    for i, r in enumerate(raw.bundle["relations"]):
        if r["id"] in witness_ids(raw):
            witnesses.append({"pointer": f"/relations/{i}", "record": r, "disposition": projection.ledger[i]})
    write_jsonl(root / "uncertainty-witnesses.jsonl", witnesses)
    labels = [u["alias"] for u in projection.units]
    if method in ("rldec", "msextractor", "hierdec"):
        emit("vocabulary.json", lambda: write_json(root / "vocabulary.json", projection.vocabulary))
        if method == "hierdec":
            emit("structural/class_calls.npy", lambda: write_npy(root / "structural/class_calls.npy", projection.calls))
            emit("semantic/class_tfidf.npy", lambda: write_npy(root / "semantic/class_tfidf.npy", projection.tfidf.matrix))
            for kind in ("structural", "semantic"):
                write_json(root / kind / "class_names.json", labels)
            write_json(
                root / "hierdec-input.json",
                {
                    "granularity": "MODULE",
                    "structural": "structural/class_calls.npy",
                    "semantic": "semantic/class_tfidf.npy",
                    "clustering": {"atoms": labels},
                },
            )
        else:
            emit("class_tfidf.parquet", lambda: write_parquet(root / "class_tfidf.parquet", projection.tfidf.matrix, labels, projection.tfidf.vocabulary))
            if method == "rldec":
                emit("class_interactions.parquet", lambda: write_parquet(root / "class_interactions.parquet", projection.interactions, labels, labels))
                emit("class_word_count.parquet", lambda: write_parquet(root / "class_word_count.parquet", projection.semantic, labels, labels))
            else:
                emit("class_calls.parquet", lambda: write_parquet(root / "class_calls.parquet", projection.calls, labels, labels))
    elif method == "mo2om":
        emit("module_calls.parquet", lambda: write_parquet(root / "module_calls.parquet", projection.calls, labels, labels))
        write_jsonl(
            root / "call-occurrences.jsonl",
            (r for r in projection.contributions if r["question"] == "CALLABLE_DECLARATION"),
        )
    elif method == "monoembed":
        write_json(
            root / f"analysis/{raw.subject}/typeData.json",
            [
                {"serviceName": "NO_NAME_FOUND_0", "fullName": d["alias"], "content": d["content"]}
                for d in projection.documents()
            ],
        )
    elif method == "magnet":
        write_csv(
            root / "nodes.csv",
            (
                {"id": u["id"], "alias": u["alias"], "file_id": u["file_id"], "owner_id": u["owner_id"] or ""}
                for u in units
            ),
            fieldnames=["id", "alias", "file_id", "owner_id"],
        )
        write_jsonl(root / "occurrences.jsonl", projection.op_occurrences)
        emit("adjacency.npz", lambda: write_adjacency_npz(root / "adjacency.npz", projection.adjacency()))
    elif method == "data-centric":
        from .dcp import write_dcp

        write_dcp(root, raw, projection, dcp_binding)
    else:
        raise ValueError("unknown Python method")
    write_json(root / "manifest.json", package_members(root))


def publish(output_root, run_id, projection, expected, method, dcp_binding=None, reuse=None):
    from .verify import verify_package

    check(projection.raw.binding is not None, "publication requires an authenticated exact-reader context")
    check(run_id and all(c.isalnum() or c in "-_" for c in run_id), "unsafe run ID")
    parent = Path(output_root) / method / projection.raw.subject
    destination = parent / run_id
    check(not destination.exists(), "published destination exists; authenticate and reuse, never overwrite")
    parent.mkdir(parents=True, exist_ok=True)
    stage = parent / (".stage-" + run_id + "-" + uuid.uuid4().hex)
    stage.mkdir()
    try:
        dependencies = publication_dependencies(projection.raw, method, dcp_binding)
        write_payload(stage, projection, method, dcp_binding, reuse)
        receipt = verify_package(stage, projection.raw, expected, published=False)
        write_json(stage / "receipt.json", receipt)
        write_json(
            stage / "publication.json",
            {
                "status": "PUBLISHED_ADAPTED_INPUT",
                "method": method,
                "subject": projection.raw.subject,
                "manifest_sha256": receipt["manifest_sha256"],
                "receipt_sha256": identity(stage / "receipt.json")["sha256"],
            },
        )
        # No writer-owned scientific or terminal file is modified after this check.
        final_publication_check(stage, projection.raw, method, receipt, dependencies, dcp_binding)
        stage.rename(destination)
    except BaseException:
        # Retain failed staging as evidence; it has no selectable published destination.
        raise
    return {
        "method": method,
        "subject": projection.raw.subject,
        "actual_emitted_input": True,
        "status": "INDEPENDENTLY_VERIFIED_ADAPTED_INPUT",
        "path": str(destination.resolve()),
        "manifest": identity(destination / "manifest.json"),
        "receipt": identity(destination / "receipt.json"),
        "implementation_digest": receipt["implementation_digest"],
        "observations": projection.observations(),
    }
