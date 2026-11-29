"""One ordinary representation and one AP fit, using the released Colab backend."""
from pathlib import Path
import sys

from contracts import identity, read, sha, verify, write, zip_files
from hosted_control import NUMERIC, finalize_fit, hosted_only, run_context, writer
from runtime_cache import make_backend


def validate_generation(plan, cell, generation, raw):
    job = cell["representation"]
    runtime = generation["generation_runtime"]
    if (generation["producer"] != job["producer"] or generation["job_id"] != job["job_id"]
            or generation["axis_sha256"] != cell["axis"]["sha256"] or sha(raw) != generation["raw_sha256"]
            or runtime["condition_source_id"] != plan["runtime_source_id"] or runtime["packages"] != NUMERIC
            or runtime["python"] != "3.11.11" or runtime.get("dtype") != "bfloat16"
            or "L4" not in runtime["gpu"].split(",")[0]
            or runtime["encoder_packages"] != job["producer"]["encoder_packages"]):
        raise ValueError("Representation differs from the exact bound input, encoder recipe or L4 generation")


def execute(root, drive):
    hosted_only()
    plan = read(root/"HOSTED_PLAN.json")
    cell = plan["conditions"][0]
    backend = make_backend(root, drive, plan)
    job = cell["representation"]
    rawdir = drive/"representations"/job["job_id"]
    attempt = drive/plan["campaign_id"]/"attempt"
    context = run_context(plan, cell, plan["repeat_ids"][0])
    with writer(rawdir):
        generation = read(rawdir/"generation.json")
        raw = rawdir/"raw.pq"
        if generation is None:
            runtime = backend.runtime(encoding=True)
            raw = backend.produce(cell, rawdir, runtime)
            generation = dict(job_id=job["job_id"], producer=job["producer"], raw_sha256=sha(raw),
                              axis_sha256=cell["axis"]["sha256"], generation_runtime=runtime)
            write(rawdir/"generation.json", generation, exclusive=True)
        validate_generation(plan, cell, generation, raw)
        backend.validate_raw(raw, cell)
    with writer(attempt):
        if not (attempt/"ap-fit-complete.json").exists():
            runtime = backend.runtime(encoding=False)
            parameters = dict(cell["ap"], random_state=context["repeat_id"])
            marker = dict(context, attempt=1, job_id=job["job_id"], axis_sha256=cell["axis"]["sha256"],
                          parameters=parameters, raw_sha256=generation["raw_sha256"], runtime=runtime)
            write(attempt/"ap-attempt.json", marker, exclusive=True)
            outcome = backend.fit(raw, cell, parameters)
            write(attempt/"ap-fit-complete.json", dict(outcome, context=context, attempt_identity=identity(marker),
                  raw_sha256=marker["raw_sha256"], runtime=runtime), exclusive=True)
        result = finalize_fit(root, cell, context, attempt)
        members = {n: attempt/n for n in ("ap-attempt.json", "ap-fit-complete.json", "native-result.json")}
        members.update({"raw.pq": raw, "axis.json": verify(cell["axis"], root),
                        "generation.json": rawdir/"generation.json"})
        dest = attempt.parent/"native-return.zip"
        print(result["status"], zip_files(dest, members, {"job": plan["campaign_id"]})["path"])


if __name__ == "__main__":
    execute(Path(sys.argv[1]), Path(sys.argv[2]))
