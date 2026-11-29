"""Execute the data-centric table and Java source stages on an emitted ORM/source package."""
from collections import Counter
import os
from pathlib import Path
import shutil
import string
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT / "scripts")]
from external_implementation import BINDING, NativeModules, verified_files
from adapter_package import Package, arguments, check_invocation, contained, destination, invocation, read, require, sha


def run_command(cmd, cwd, stdout=None):
    status = subprocess.call(cmd, cwd=cwd, stdout=stdout)
    if status:
        raise SystemExit(status)


def main():
    p = arguments(__doc__)
    p.add_argument("--table-k", type=int, help="Required number of Ward table clusters")
    p.add_argument("--resources", type=Path, default=ROOT/"resources")
    p.add_argument("--implementation-root", type=Path, help="Absolute directory containing the authorized DCP worker (run only)")
    args = p.parse_args()
    if args.action == "run":
        try:
            files = verified_files(args.implementation_root)
        except (OSError, ValueError) as exc:
            p.error(str(exc))
    pkg = Package(args.package, "data-centric")
    view = read(pkg.member("source-view-manifest.json"))
    require(view["schema_version"] == "m2m-source-view-manifest-v1" and view["subject_id"] == pkg.subject
            and view["records"], "Expected governed Java source records")
    rows = view["records"]
    for r in rows:
        require(r["materialized_path"] == "governed-source-view/"+r["source_path"] and r["byte_preserving"] and
                pkg.members.get(r["materialized_path"]) == r["materialized_sha256"] == r["original_sha256"],
                "Missing or changed governed source file")
    data = pkg.member("data.json")
    require(any("/src/main/java/" in "/"+r["source_path"] or "/src/net/jforum/" in "/"+r["source_path"]
                for r in rows), "This native Java frontend requires its supported production source layout")
    resources = args.resources.resolve()
    if args.action == "run":
        require(args.table_k is not None and 1 <= args.table_k <= len(read(data)), "Supply a valid --table-k for this schema")
        binding = read(ROOT/"config/resource-binding.json")
        for item in binding["files"]:
            path = contained(resources, item["path"])
            require(path.is_file() and sha(path) == item["sha256"], f"Missing or changed resource: {path}")
    inputs = [pkg.root, resources]
    if args.action == "run":
        inputs.append(args.implementation_root)
    out = destination(args.out, args.action == "run", *inputs)
    directory = out/"Data"/pkg.subject
    if args.action == "run":
        invocation(pkg, out, dict(table_k=args.table_k, resources=str(resources),
                                  implementation_root=str(args.implementation_root.resolve()),
                                  implementation_binding_sha256=sha(BINDING)))
        os.chdir(out)
        os.environ.update({f"DCP_MODEL_{key}": str(resources / path.removeprefix("/resources/"))
                           for key, path in binding["models"].items()})
        os.environ.update(NLTK_DATA=str(resources/"nltk_data"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          MPLBACKEND="Agg", MPLCONFIGDIR=str(out/"mpl"), CUDA_VISIBLE_DEVICES="", OMP_NUM_THREADS="1",
                          OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", TOKENIZERS_PARALLELISM="false")
        sys.meta_path.insert(0, NativeModules(files))
        jars = []
        for item in read(ROOT/"config/java-dependencies.json"):
            jar = contained(resources, item["path"])
            require(jar.is_file() and sha(jar) == item["sha256"], f"Missing or changed Java dependency: {jar}")
            jars.append(str(jar))
        classpath = os.pathsep.join(jars)
        classes = out/"build/classes"
        classes.mkdir(parents=True)
        run_command(["javac","-encoding","UTF-8","-cp",classpath,"-d",str(classes),
                     *[str(path) for name, path in files.items() if name.endswith(".java")]], out)
        directory.mkdir(parents=True)
        src = directory/pkg.subject
        for r in rows:
            to = contained(src, r["source_path"])
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pkg.member(r["materialized_path"]), to)
        shutil.copyfile(data, directory/"data.json")
        work = out/"sourceCodeParser"
        work.mkdir()
        shutil.copyfile(files["sourceCodeParser/vide"], work/"vide")
        import nltk
        nltk.data.path[:] = [str(resources/"nltk_data")]
        import ClusteringDatabase as database
        import ClusteringSourceCode as source
        tables = database.main(f"Data/{pkg.subject}/data.json", pkg.subject, args.table_k)
        with (out/"java-trace.txt").open("xb") as stream:
            run_command(["java","-cp",os.pathsep.join([str(classes), *jars]),"Javamain",src.as_posix()], work, stream)
        for name in ("AllClasses.txt","ClassTable.txt","methodCalls.txt"):
            require((directory/name).is_file(), f"Java extraction did not produce {name}; inspect java-trace.txt")
        clusters = source.main(f"Data/{pkg.subject}/AllClasses.txt", tables, pkg.subject)
        from serialization import ShowCluster
        ShowCluster(clusters, pkg.subject)
    check_invocation(pkg, out)
    trace = (out/"java-trace.txt").read_text(encoding="utf-8").splitlines()
    visited = {s.split("\t",1)[1].lstrip("/") for s in trace if s.startswith("DCP_FILE\t")}
    require(visited and visited <= {r["source_path"] for r in rows}, "Java trace differs from the governed source tree")
    extracted = [s.split("\t") for s in trace if s.startswith("DCP_CLASS\t")]
    layers = ("Entity", "DataAccess", "Mapper", "Service", "Controller", "Other")
    ordered = [s[1] for layer in layers for s in extracted if s[3] == layer and s[4] == "true"]
    native_names = [s.split(":",1)[0] for s in (directory/"AllClasses.txt").read_text().splitlines()]
    require(ordered == native_names, "Native class rows differ from the Java extraction trace")
    lines = (directory/"microservices.txt").read_text().splitlines()
    if not lines:
        print("NATIVE_EMPTY_SELECTOR: native serializer wrote an empty selection")
        raise SystemExit(2)
    groups = []
    for line in lines:
        if line == f"cluster: {len(groups)}":
            groups.append([])
        else:
            require(groups and line.strip(), "Invalid native cluster record")
            groups[-1].append(line.strip())
    keys = [name.lower().translate(str.maketrans("", "", string.punctuation)) for name in native_names]
    assigned = Counter(n for group in groups for n in group)
    require(assigned and not assigned-Counter(keys), "Assignment outside native source records")
    print(f"{len(groups)} groups, {assigned.total()}/{len(keys)} native records assigned")


if __name__ == "__main__":
    main()
