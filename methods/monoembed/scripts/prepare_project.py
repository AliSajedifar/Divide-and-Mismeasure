"""Prepare one Java R10 document population for Colab, or verify its native return."""
import argparse
import ast
import hashlib
from pathlib import Path
import sys
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PAY = ROOT/"hosted"
sys.path[:0] = [str(ROOT.parent/"scripts"), str(PAY/"runtime")]
from adapter_package import Package, check_invocation, destination, invocation, require
from contracts import archive_check, identity, read, sha, write, zip_files, verify
from hosted_control import finalize_fit, run_context
from hosted_one import validate_generation

ASSETS = ("pins.json", "asset-pins.json", "adapter-downloads.json", "environment-pins.json",
          "requirements.txt", "MONOEMBED_CODE_LICENSE.txt", "MONOEMBED_DATA_LICENSE.txt")
RUNTIME = ("contracts.py", "hosted_control.py", "hosted_science.py", "low_memory.py", "runtime_cache.py")


def notebook(job, digest):
    setup = f"""from google.colab import drive
from pathlib import Path
import hashlib, os, sys, zipfile, subprocess
drive.mount('/content/drive')
drive_root = Path('/content/drive/MyDrive/MonoEmbed-projects')
transfer = drive_root / '{job}' / 'payload.zip'
assert hashlib.sha256(transfer.read_bytes()).hexdigest() == '{digest}', 'Wrong payload'
root = Path('/content') / '{job}'
root.mkdir(exist_ok=True)
with zipfile.ZipFile(transfer) as archive:
    archive.extractall(root)
sys.path.insert(0, str(root/'runtime'))
from contracts import archive_check
archive_check(transfer)
from hosted_control import setup
from runtime_cache import needs_access
import json
rep = json.loads((root/'HOSTED_PLAN.json').read_text())['conditions'][0]['representation']['job_id']
encoding = not (drive_root/'representations'/rep/'generation.json').is_file()
python = setup(root, 'encoder' if encoding else 'ap')
"""
    execute = """from getpass import getpass
secret = getpass('Hugging Face token with gated model access: ') if encoding and needs_access(root) else ''
env = dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
           PYTHONNOUSERSITE='1', TOKENIZERS_PARALLELISM='false', PYTHONDONTWRITEBYTECODE='1')
try:
    subprocess.run([str(python), '-B', str(root/'runtime/hosted_one.py'), str(root), str(drive_root)],
                   env=env, input=secret+chr(10), text=True, check=True)
finally:
    del secret
"""
    cells = []
    for script in (setup, execute):
        ast.parse(script)
        cells.append(dict(cell_type="code", execution_count=None, metadata={}, outputs=[], source=script.splitlines(True)))
    return dict(nbformat=4, nbformat_minor=4, cells=cells, metadata={"accelerator":"GPU",
                "kernelspec":{"display_name":"Python 3","language":"python","name":"python3"}})


def runtime_members():
    members = {n: PAY/n for n in ASSETS}
    members["NOTICE.md"] = PAY / "NOTICE.md"
    members["Apache-2.0.txt"] = ROOT.parent / "notices" / "Apache-2.0.txt"
    members.update({"runtime/"+n: PAY/"runtime"/n for n in RUNTIME})
    members["runtime/hosted_one.py"] = Path(__file__).with_name("hosted_one.py")
    return members


def prepare(pkg, out, repeat):
    docname = f"analysis/{pkg.subject}/typeData.json"
    original = read(pkg.member(docname))
    require([d["fullName"] for d in original] == pkg.names, "Document order differs from TYPE manifest")
    docs = [dict(ordinal=i, native_key=f"{pkg.subject}.{d['serviceName']}.{d['fullName']}", content=d["content"])
            for i,d in enumerate(original)]
    require(len({r["native_key"] for r in docs}) == len(docs), "Duplicate native document keys")
    axis = [dict(ordinal=r["ordinal"], native_key=r["native_key"],
                 content_sha256=hashlib.sha256(r["content"].encode()).hexdigest()) for r in docs]
    job = "project-"+uuid.uuid4().hex
    invocation(pkg, out, {"campaign": job, "repeat": repeat})
    write(out/"documents.json", docs)
    write(out/"axis.json", axis)
    members = runtime_members()
    runtime_id = identity({k:sha(v) for k,v in members.items()})
    def spec(name):
        return dict(path=name, bytes=(out/name).stat().st_size, sha256=sha(out/name))
    producer = dict(documents=spec("documents.json"), axis=spec("axis.json"), recipe_sha256=sha(PAY/"pins.json"),
                    runtime_source_id=runtime_id, package_sha256=sha(pkg.root/"package-checksums.sha256"),
                    source_sha256=pkg.members[docname], encoder_packages=read(PAY/"environment-pins.json")["packages"])
    cell = dict(subject=pkg.subject, cell_id=job, arm="OwnProject", condition="Java R10 documents, pinned L4 AP",
                language="java", rows=len(docs), documents=producer["documents"], axis=producer["axis"],
                representation=dict(job_id=identity(producer), mode="ENCODE_ONCE", producer=producer),
                ap=dict(affinity="euclidean", damping=.8, max_iter=200, convergence_iter=15, preference=None,
                        copy=True, verbose=False))
    plan = dict(campaign_id=job, runtime_source_id=runtime_id, conditions=[cell], repeat_ids=[repeat])
    write(out/"HOSTED_PLAN.json", plan)
    members.update({n:out/n for n in ("documents.json","axis.json","HOSTED_PLAN.json")})
    payload = zip_files(out/"payload.zip", members, dict(job=job))
    write(out/"run.ipynb", notebook(job, payload["sha256"]))
    print(f"{len(docs)} documents. Copy payload.zip to MyDrive/MonoEmbed-projects/{job}/ and open run.ipynb on Colab L4.")


def receive(pkg, out, archive):
    import numpy as np
    import pandas as pd
    from tempfile import TemporaryDirectory
    cfg = check_invocation(pkg, out)
    plan = read(out/"HOSTED_PLAN.json")
    cell = plan["conditions"][0]
    original = read(pkg.member(f"analysis/{pkg.subject}/typeData.json"))
    expected = [dict(ordinal=i, native_key=f"{pkg.subject}.{d['serviceName']}.{d['fullName']}",
                     content_sha256=hashlib.sha256(d["content"].encode()).hexdigest()) for i,d in enumerate(original)]
    require(archive is not None, "Supply --return-file downloaded from this job's Drive directory")
    manifest = archive_check(archive)
    require(manifest["job"] == plan["campaign_id"] == cfg["campaign"] and
            {r["path"] for r in manifest["files"]} == {"raw.pq","axis.json","generation.json","ap-attempt.json",
            "ap-fit-complete.json","native-result.json"}, "Wrong ordinary run or return members")
    with TemporaryDirectory(dir=out) as tmp:
        stage = Path(tmp)
        with zipfile.ZipFile(archive) as z:
            z.extractall(stage)
        require(expected == read(stage/"axis.json") == read(verify(cell["axis"],out)), "Returned axis differs")
        generation = read(stage/"generation.json")
        raw = stage/"raw.pq"
        validate_generation(plan, cell, generation, raw)
        frame = pd.read_parquet(raw)
        require(frame.index.tolist() == [r["native_key"] for r in expected] and
                frame.columns.tolist() == [f"f{i}" for i in range(4096)] and
                set(map(str,frame.dtypes)) == {"float32"} and np.isfinite(frame.values).all(), "Invalid raw array")
        result = finalize_fit(out, cell, run_context(plan,cell,cfg["repeat"]), stage)
        require(result["raw_sha256"] == generation["raw_sha256"], "Fit used different raw bytes")
        print(result["status"], len(result["native_assignments"]), "ordered assignments")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["prepare","check","receive"])
    p.add_argument("--package", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--repeat", type=int, default=0, choices=range(5))
    p.add_argument("--return-file", type=Path)
    args = p.parse_args()
    pkg = Package(args.package, "monoembed")
    out = destination(args.out, args.action == "prepare", pkg.root)
    if args.action == "prepare":
        prepare(pkg, out, args.repeat)
    cfg = check_invocation(pkg, out)
    manifest = archive_check(out/"payload.zip")
    require(manifest["job"] == cfg["campaign"], "Wrong prepared job")
    for item in manifest["files"]:
        if item["path"] in ("axis.json", "documents.json", "HOSTED_PLAN.json"):
            verify(item, out)
    member_hashes = {r["path"]: r["sha256"] for r in manifest["files"]}
    sources = {name: sha(path) for name, path in runtime_members().items()}
    require(set(member_hashes) == set(sources) | {"axis.json", "documents.json", "HOSTED_PLAN.json"} and
            all(member_hashes[name] == digest for name, digest in sources.items()), "Payload runtime differs from this producer")
    plan = read(out/"HOSTED_PLAN.json")
    cell, = plan["conditions"]
    producer = cell["representation"]["producer"]
    require(plan["campaign_id"] == cfg["campaign"] and plan["repeat_ids"] == [cfg["repeat"]] and
            plan["runtime_source_id"] == producer["runtime_source_id"] == identity(sources) and
            producer["package_sha256"] == sha(pkg.root/"package-checksums.sha256") and
            cell["representation"]["job_id"] == identity(producer), "Prepared producer identity mismatch")
    raw_docs = read(pkg.member(f"analysis/{pkg.subject}/typeData.json"))
    expected = [dict(ordinal=i, native_key=f"{pkg.subject}.{d['serviceName']}.{d['fullName']}", content=d["content"])
                for i,d in enumerate(raw_docs)]
    require([d["fullName"] for d in raw_docs] == pkg.names and expected == read(verify(cell["documents"], out)),
            "Prepared document content or order differs from the package")
    expected_axis = [dict(ordinal=d["ordinal"], native_key=d["native_key"],
                          content_sha256=hashlib.sha256(d["content"].encode()).hexdigest()) for d in expected]
    require(expected_axis == read(verify(cell["axis"], out)), "Prepared axis differs from the package")
    nb = read(out/"run.ipynb")
    require(nb == notebook(cfg["campaign"], sha(out/"payload.zip")), "Notebook/payload mismatch")
    print("Payload inventory and notebook verified", len(manifest["files"]), "files")
    if args.action == "receive":
        receive(pkg, out, args.return_file)


if __name__ == "__main__":
    main()
