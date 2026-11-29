"""Run the local class-matrix evolutionary search and validate its native files."""
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT)]
from adapter_package import Package, arguments, check_invocation, destination, invocation, read, require


def main():
    import numpy as np
    import pandas as pd
    from msextractor import decompose

    parser = arguments(__doc__)
    parser.add_argument("--config", type=Path, help="Native search parameters; defaults to the normal CLI budget")
    args = parser.parse_args()
    pkg = Package(args.package, "msextractor")
    opts = read(args.config) if args.config else dict(max_n_clusters=7, ngen=2000, pop_size=100,
                                                       cx_pb=.3, mut_pb=.5, att_mut_pb=.09, seed=None)
    require(set(opts) == {"max_n_clusters","ngen","pop_size","cx_pb","mut_pb","att_mut_pb","seed"}
            and opts["ngen"] >= 1 and opts["pop_size"] >= 2 and 2 <= opts["max_n_clusters"]
            and all(0 <= opts[k] <= 1 for k in ("cx_pb","mut_pb","att_mut_pb")), "Invalid search configuration")
    for filename, columns in [("class_calls.parquet", pkg.names),
                              ("class_tfidf.parquet", read(pkg.member("vocabulary-manifest.json"))["vocabulary"])]:
        frame = pd.read_parquet(pkg.member(filename))
        if "__entity__" in frame.columns:
            frame = frame.set_index("__entity__")
        require(frame.index.tolist() == pkg.names and frame.columns.tolist() == columns and
                frame.index.is_unique and frame.columns.is_unique and np.isfinite(frame.values).all(),
                f"Invalid axis or values: {filename}")
    out = destination(args.out, args.action == "run", pkg.root)
    if args.action == "run":
        invocation(pkg, out, dict(opts, calculate_stats=True))
        result = decompose(app_name=pkg.subject, output_path=str(out / "native"), parser_type="local",
                           calls_path=str(pkg.member("class_calls.parquet")), tfidf_path=str(pkg.member("class_tfidf.parquet")),
                           calculate_stats=True, **opts)
    expected = check_invocation(pkg, out)
    paths = list((out / "native" / pkg.subject).glob("*/decomposition.json"))
    require(len(paths) == 1, "Expected one native decomposition")
    path = paths[0]
    saved = read(path)
    members = [n for group in saved["partitions"] for n in group["classes"]]
    settings = read(path.with_name("hyperparams.json"))
    history = read(path.with_name("logbook.json"))
    require(Counter(members) == Counter(pkg.names) and settings["pop_size"] == expected["pop_size"] and
            [x["gen"] for x in history] == list(range(expected["ngen"]+1)), "Incomplete search or partition")
    if expected.get("calculate_stats") or any("avg" in entry for entry in history):
        for entry in history:
            for name in ("min", "max", "avg", "std"):
                values = np.asarray(entry.get(name), dtype=float)
                require(values.shape == (3,) and np.isfinite(values).all(),
                        f"Invalid {name} fitness statistics in generation {entry['gen']}")
    if args.action == "run":
        require(result == saved, "Serialized decomposition differs from native return")
    print(f"{len(history)-1} generations, {len(members)} atoms, {len(saved['partitions'])} groups: {path}")


if __name__ == "__main__":
    main()
