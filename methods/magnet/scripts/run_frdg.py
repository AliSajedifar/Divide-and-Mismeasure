"""Train MAGNET on a Java Adapter FRDG package with the identifier fallback enabled."""
import ast
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT / "graph_embedding")]
from adapter_package import Package, arguments, check_invocation, destination, invocation, read, require, save, sha


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def write_rows(path, rows, delimiter=","):
    with path.open("x", encoding="utf-8", newline="") as stream:
        csv.writer(stream, delimiter=delimiter).writerows(rows)


def main():
    import numpy as np
    p = arguments(__doc__)
    p.add_argument("--config", type=Path, help="Candidate K values and native updates per K")
    p.add_argument("--nltk-data", type=Path, default=ROOT/"resources/nltk_data",
                   help="Directory containing the pinned corpora/wordnet.zip")
    args = p.parse_args()
    pkg = Package(args.package, "magnet")
    contract = read(pkg.member("adapted-runner-contract.json"))
    require(contract["schema_version"] == "magnet-parser-frdg-runner-contract-v3", "Unsupported FRDG contract")
    axis = records(pkg.member("nodes.csv"))
    ids = [r["canonical_id"] for r in axis]
    docs = [json.loads(line) for line in pkg.member("method-documents.jsonl").read_text(encoding="utf-8").splitlines()]
    require(ids == [e["canonical_id"] for e in pkg.order["entries"]] == [d["canonical_id"] for d in docs],
            "Executable order differs across graph, documents and entity manifest")
    aliases = {}
    for r, d in zip(axis, docs):
        require(r["document_hash"] == hashlib.sha256(d["document"].encode()).hexdigest() and
                all(r[k] == d[k] for k in ("signature","qualified_type","owner_id","path")), "Invalid document binding")
        member = r["signature"].split("(")[0]
        r["semantic_member"] = r["qualified_type"].split(".")[-1] if member == "<init>" else member
        aliases[r["canonical_id"]] = r["qualified_type"] + "." + r["semantic_member"]
    owners = list(dict.fromkeys(r["qualified_type"] for r in axis))
    pairs = records(pkg.member("occurrences.csv"))
    with np.load(pkg.member("adjacency.npz"), allow_pickle=False) as data:
        adjacency = data["adjacency"]
    require(adjacency.shape == (len(ids), len(ids)), "Invalid executable adjacency shape")
    pos = {key: i for i, key in enumerate(ids)}
    expected = np.zeros_like(adjacency)
    for pair in pairs:
        a, b = pos[pair["source"]], pos[pair["target"]]
        if a != b:
            expected[a,b] = expected[b,a] = 1
    require(np.array_equal(expected, adjacency), "Graph differs from admitted call occurrences")
    grid = list(range(2, len(owners)//2))
    cfg = read(args.config) if args.config else dict(candidates=grid, epochs_per_candidate=1000)
    ks, epochs = cfg["candidates"], cfg["epochs_per_candidate"]
    require(ks and len(set(ks)) == len(ks) and all(type(k) is int and k in grid for k in ks) and
            type(epochs) is int and epochs > 0, f"Expected distinct K values from {grid} and positive updates")
    out = destination(args.out, args.action == "run", pkg.root, args.nltk_data)
    if args.action == "run":
        nltk_data = args.nltk_data.resolve()
        invocation(pkg, out, dict(**cfg, nltk_data=str(nltk_data)))
        os.chdir(out)
        os.environ.update(MPLBACKEND="Agg", MPLCONFIGDIR=str(out/"mpl"), CUDA_VISIBLE_DEVICES="",
                          NLTK_DATA=str(nltk_data))
        archive = nltk_data/"corpora/wordnet.zip"
        require(archive.is_file(), f"Missing pinned WordNet archive: {archive}. Run scripts/setup_resources.py.")
        require(sha(archive) == "cbda5ea6eef7f36a97a43d4a75f85e07fccbb4f23657d27b4ccbc93e2646ab59",
                f"WordNet resource mismatch: {archive}")
        import nltk
        nltk.data.path[:] = [str(nltk_data)]
        import embeddings
        import train
        model, feats, lexical = embeddings.create_adapted_embeddings(axis, lexical_fallback=True)
        require(feats.shape == (len(ids),100) and np.isfinite(feats).all(), "Invalid Word2Vec feature population")
        save(out/"node-axis.json", axis)
        save(out/"lexical-provenance.json", lexical)
        model.save(str(out/"word2vec.model"))
        np.savez(out/"graph_data.npz", adjacency=adjacency, features=feats.astype(np.float64))
        write_rows(out/"call_graph.csv", ((r["source"], r["target"]) for r in pairs), ";")
        write_rows(out/"method_with_body.csv", ((r["canonical_id"],r["path"],r["document"]) for r in docs))
        write_rows(out/"classesList.csv", ((owner,) for owner in owners))
        train.FLAGS(["frdg", f"--n_epochs={epochs}"])
        def observe(event, **data):
            if event == "assignments":
                require(data["soft"].shape == (len(ids),data["k"]) and np.isfinite(data["soft"]).all() and
                        np.array_equal(data["soft"].argmax(axis=1), data["hard"]), "Invalid DMoN assignments")
                np.savez(out/f"assignments-k{data['k']}.npz", soft=data["soft"], hard=data["hard"])
        train.run_training(out.as_posix(), ids, len(owners), aliases, observe, candidates=ks)
    cfg = check_invocation(pkg, out)
    import pandas as pd
    from sklearn.preprocessing import StandardScaler
    frame = pd.read_csv(out/"results.csv", sep=";")
    require(frame["nb_clusters"].tolist() == cfg["candidates"], "Incomplete candidate grid")
    with np.load(out/"graph_data.npz", allow_pickle=False) as graph:
        require(np.array_equal(graph["adjacency"], adjacency) and graph["features"].shape == (len(ids),100)
                and np.isfinite(graph["features"]).all(), "Saved graph or feature rows differ")
    for _, row in frame.iterrows():
        k = int(row["nb_clusters"])
        with np.load(out/f"assignments-k{k}.npz", allow_pickle=False) as candidate:
            soft, hard = candidate["soft"], candidate["hard"]
        require(soft.shape == (len(ids), k) and np.isfinite(soft).all() and
                np.array_equal(soft.argmax(axis=1), hard), f"Invalid saved assignments for K={k}")
        expected_groups = {}
        for atom, label in zip(ids, hard):
            expected_groups.setdefault(int(label), []).append(atom)
        require(expected_groups == ast.literal_eval(row["community_dict"]), f"Candidate membership differs for K={k}")
    for name in ("chd_value", "chm_value"):
        frame[name] = frame[name].map(lambda s: ast.literal_eval(s)[0])
    frame["criteria"] = StandardScaler().fit_transform(frame[["smq_value","cmq_value","chd_value","chm_value"]]).sum(axis=1)
    best = frame.sort_values("criteria", ascending=False).iloc[0]
    with (out/"_bestCLuster.csv").open(newline="", encoding="utf-8") as stream:
        groups = list(csv.reader(stream))
    require(groups == list(ast.literal_eval(best["community_dict"]).values()) and
            Counter(n for group in groups for n in group) == Counter(ids), "Selected native groups disagree")
    print(f"{len(ids)} executable nodes, {len(frame)} candidates, selected K={best['nb_clusters']}")


if __name__ == "__main__":
    main()
