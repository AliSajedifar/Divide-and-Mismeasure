"""Train a fresh CombSequential policy, restore it and read its last greedy episode."""
from collections import Counter
from math import isfinite
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / "scripts"), str(ROOT)]
from adapter_package import Package, arguments, check_invocation, destination, invocation, read, require


def main():
    from rldec.r10_input import verify_package
    p = arguments(__doc__)
    p.add_argument("--config", type=Path, default=ROOT / "config/cpu.json")
    p.add_argument("--iterations", type=int, default=20)
    args = p.parse_args()
    pkg = Package(args.package, "rldec")
    verify_package(pkg.root, pkg.subject)
    config = args.config.resolve()
    out = destination(args.out, args.action == "run", pkg.root)
    model = "combsequential"
    if args.action == "run":
        opts = read(config)
        require(opts.get("num_gpus") == 0 and args.iterations > 0, "Expected a CPU config and positive iterations")
        invocation(pkg, out, dict(iterations=args.iterations, config=opts))
        os.chdir(out)
        os.environ.pop("RAY_ADDRESS", None)
        os.environ.update(RAY_USAGE_STATS_ENABLED="0", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1",
                          PYTHONDONTWRITEBYTECODE="1", TUNE_RESULT_DIR=str(out / "ray-results"))
        import ray
        from rldec.train_model import train_model
        from rldec.decompose import generate_decomposition
        try:
            ray.init(address="local", num_gpus=0, include_dashboard=False, _temp_dir=str(out / "ray"),
                     object_store_memory=512 * 1024 * 1024)
            train_model(pkg.subject, rldec_approach=model, n_iterations=args.iterations,
                        config_path=str(config), output_path=str(out / "training"), model_name=model,
                        eval_model=False, granularity="class", package_path=str(pkg.root), data_format="parquet")
            generate_decomposition(pkg.subject, models_path=str(out / "training"), model_name=model,
                                   output_path=str(out / "decomposition"), num_episodes=1, select_strategy="last")
        finally:
            ray.shutdown()
    cfg = check_invocation(pkg, out)
    history = read(out / "training" / pkg.subject / model / "result.json")
    parts = read(out / "decomposition/decomposition.json")
    updates = history[-1]["info"]["learner"]["default_policy"]["num_grad_updates_lifetime"]
    require(len(history) == cfg["iterations"] and updates > 0 and
            Counter(n for group in parts.values() for n in group) == Counter(pkg.names),
            "Missing learning updates, reports or native assignments")
    print(f"{history[-1]['num_env_steps_sampled']} samples, {updates} updates, {len(parts)} occupied groups")
    for report in history:
        if report["episodes_this_iter"]:
            require(isfinite(report["episode_reward_mean"]), "Non-finite completed training episode reward")
        learner = report["info"]["learner"].get("default_policy")
        if learner:
            require(all(isfinite(v) for v in learner["td_error"]) and
                    isfinite(learner["learner_stats"]["grad_gnorm"]), "Non-finite DQN update")
    marker = "finished episode 0 with cumulative reward "
    rewards = [float(line.split(marker)[1]) for line in (out / "decomposition/logs.log").read_text().splitlines()
               if marker in line]
    require(len(rewards) == 1 and isfinite(rewards[0]), "Missing or non-finite restored episode reward")
    print(f"Restored episode cumulative reward {rewards[0]}")


if __name__ == "__main__":
    main()
