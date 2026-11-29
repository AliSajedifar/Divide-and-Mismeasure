"""Run the supplied Java scanner, UniXcoder and both native NOCD branches."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT / "scripts")]
from adapter_package import Package, arguments, check_invocation, destination, invocation, read, require, sha
from verify_implementation import verify_implementation


def main():
    p = arguments(__doc__)
    p.add_argument("--implementation-root", type=Path, help="Local root of the authorized benchmark-adapted worker")
    p.add_argument("--model", type=Path, help="Local directory containing the pinned UniXcoder snapshot")
    p.add_argument("--clusters", type=int, default=3)
    p.add_argument("--alpha", type=float, default=.5)
    p.add_argument("--threshold", type=float, default=.4)
    args = p.parse_args()
    pkg = Package(args.package, "mo2om")
    source = pkg.member("OneFileSource.java")
    cfg = dict(n_clusters=args.clusters, alpha=args.alpha, threshold=args.threshold)
    if args.action == "run":
        if args.implementation_root is None:
            p.error("run requires --implementation-root")
        try:
            implementation = verify_implementation(args.implementation_root)
        except (OSError, ValueError) as exc:
            p.error(str(exc))
        spec = read(ROOT / "config/model.json")
        model = (args.model or ROOT / spec["path"]).resolve()
        for item in spec["files"]:
            file = model / item["file"]
            require(file.is_file() and file.stat().st_size == item["bytes"] and sha(file) == item["sha256"],
                    f"Missing or changed UniXcoder asset: {file}")
        require(args.clusters >= 1 and 0 <= args.alpha <= 1 and 0 <= args.threshold <= 1, "Invalid NOCD settings")
    sources = (model, implementation) if args.action == "run" else ()
    out = destination(args.out, args.action == "run", pkg.root, *sources)
    if args.action == "run":
        invocation(pkg, out, dict(**cfg, model=str(model), revision=spec["revision"],
                                  implementation_manifest_sha256=sha(ROOT / "config/implementation.json")))
        cmd = [sys.executable, "-B", str(implementation / "Mo2oM.py"), "-f", str(source), "--n-clusters", str(args.clusters),
               "--alpha", str(args.alpha), "--threshold", str(args.threshold), "--model-path", str(model),
               "--work-dir", str(out / "native"), "-o", str(out / "output.json")]
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", CUDA_VISIBLE_DEVICES="",
                   PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="4", MKL_NUM_THREADS="4", PYTHONUTF8="1")
        code = subprocess.call(cmd, cwd=out, env=env)
        if code:
            raise SystemExit(code)
    cfg = check_invocation(pkg, out)
    axis = list(read(out / "native/classes.json"))
    rows = read(out / "output.json")["microservices"]
    require(axis and len(rows) == len(axis) and all(r == [-1] or
            (r and len(set(r)) == len(r) and all(type(i) is int and 0 <= i < cfg["n_clusters"] for i in r))
            for r in rows), "Invalid native scanner axis or membership rows")
    print(f"{len(axis)} scanner classes; {sum(len(r)>1 for r in rows)} overlapping, {rows.count([-1])} abstaining")


if __name__ == "__main__":
    main()
