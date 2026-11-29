"""Exercise the small CombSequential checkpoint with the saved feature paths."""
import argparse
from contextlib import ExitStack
import json
import logging
import math
from pathlib import Path
import sys
import tempfile

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rldec.decompose import generate_decomposition
from rldec.environments.sequential import SequentialEnv
from rldec.metrics import vectorized_modularity


def block_score(labels, matrix):
    groups = [np.flatnonzero(labels == g) for g in set(labels)]
    k = len(groups)
    if k == 1:
        return 0.0
    def density(a, b):
        return sum(matrix[i, j] > 0 for i in a for j in b) / (len(a) * len(b))
    return (sum(density(a, a) for a in groups) / k -
            sum(density(a, b) for a in groups for b in groups if a is not b) / (k * (k - 1)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training", type=Path, help="Small FoodFrenzy run's training directory")
    args = parser.parse_args()
    # Two groups of two. Within densities are 2/4 and 0, across 1/4 and 0.
    matrix = np.array([[0, 1, 1, 0], [1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]])
    assert vectorized_modularity(np.array([0, 0, 1, 1]), matrix) == 1/8
    assert vectorized_modularity(np.zeros(4, dtype=int), matrix) == 0

    subject, model = "foodfrenzy", "combsequential"
    config = json.loads((args.training / subject / model / "env_config.json").read_bytes())
    env = SequentialEnv(config)
    assert len(env.atoms) == 23 and not config["use_ned"] and not config["use_coverage"]
    obs, _ = env.reset()
    assert np.all(obs == 0)
    for i in range(len(obs)):
        obs, reward, done, _, _ = env.step(i % 2)
        assert np.isfinite(obs).all() and done == (i == len(obs) - 1)
        labels = np.arange(len(obs)) % 2
        expected = sum(block_score(labels, f.features) for f in env.features) if done else 0
        assert math.isclose(reward, expected, abs_tol=1e-14)

    with ExitStack() as cleanup:
        out = cleanup.enter_context(tempfile.TemporaryDirectory(prefix="restored policy "))
        cleanup.callback(logging.shutdown)
        groups = generate_decomposition(subject, models_path=str(args.training.resolve()), model_name=model,
                                        output_path=out, num_episodes=1, select_strategy="last")
        labels_by_name = {name: group for group, names in groups.items() for name in names}
        assert set(labels_by_name) == set(env.atoms) and sum(map(len, groups.values())) == len(env.atoms)
        labels = np.asarray([labels_by_name[name] for name in env.atoms])
        expected = sum(block_score(labels, f.features) for f in env.features)
        lines = (Path(out) / "logs.log").read_text().splitlines()
        steps = [float(line.split("received reward ")[1]) for line in lines if "received reward " in line]
        total, = [float(line.split("cumulative reward ")[1]) for line in lines if "cumulative reward " in line]
        assert steps[:-1] == [0] * (len(labels) - 1) and len(steps) == len(labels)
        assert sum(steps) == total and math.isclose(total, expected, abs_tol=1e-14)
        print(f"Verified {len(steps)} restored transitions and terminal block score {expected}")


if __name__ == "__main__":
    main()
