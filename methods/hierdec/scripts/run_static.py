"""Run and read the native static HierDec route on a Java R10 package."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT)]
from adapter_package import Package, arguments, check_invocation, destination, invocation, read, require


def main():
    import numpy as np
    import pandas as pd
    from hydec import generate_decomposition
    from hydec.utils.default_hyperparams import get_default_hyperparams, merge_input

    args = arguments(__doc__).parse_args()
    pkg = Package(args.package, "hierdec")
    d = read(pkg.member("hierdec-input.json"))
    atoms = d["clustering"]["atoms"]
    require(pkg.order["entity_kind"] == "TYPE" and d["approach"] == "hierDec" and
            d["granularity"] == "class" and atoms == pkg.names and len(set(atoms)) == len(atoms),
            "Expected the ordered static Java TYPE axis")
    hp = merge_input({k: d[k] for k in ("clustering", "structural", "semantic")}, get_default_hyperparams())
    for kind in ("structural", "semantic"):
        for key in ("atoms_path", "features_path"):
            hp[kind][key] = str(pkg.member(d[kind][key]))
        a = np.load(hp[kind]["features_path"], allow_pickle=False)
        require(read(hp[kind]["atoms_path"]) == atoms and a.ndim == 2 and a.shape[0] == len(atoms)
                and a.shape[1] > 0 and np.isfinite(a).all(), f"Invalid {kind} features or axis")
        if kind == "structural":
            require(a.shape[1] == len(atoms), "Expected a square call matrix")
    out = destination(args.out, args.action == "run", pkg.root)
    os.chdir(out)
    if args.action == "run":
        invocation(pkg, out, hp)
        final, layers, names, metadata = generate_decomposition(app=pkg.subject, app_repo=None,
                decomp_approach="hierDec", hyperparams_path=hp, include_metadata=True, save_output=True,
                granularity="class", is_distributed=False, use_parsing_module=False)
    check_invocation(pkg, out)
    folder = out / "logs" / pkg.subject / ("hierDec_" + pkg.subject)
    frame = pd.read_csv(folder / "layers.csv", index_col=0)
    require(frame.columns.tolist() == atoms and frame.iloc[0].tolist() == list(range(len(atoms)))
            and len(frame) > 1 and np.isfinite(frame.values).all(), "Invalid saved hierarchy or atom order")
    saved_metadata = read(folder / "experiment_metadata.json")
    require(saved_metadata["application"] == pkg.subject and saved_metadata["clustering_hps"]["atoms"] == atoms,
            "Hierarchy metadata differs from the package subject or axis")
    if args.action == "run":
        require(names == atoms and np.array_equal(frame.values, layers) and
                list(final) == frame.iloc[-1].tolist() and saved_metadata == metadata, "Native readback mismatch")
    print(f"{len(frame)} layers, {len(atoms)} atoms; selected layer {len(frame)-1}: {folder / 'layers.csv'}")


if __name__ == "__main__":
    main()
