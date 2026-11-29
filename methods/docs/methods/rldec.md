# RLDec

CombSequential trains a DQN, saves the policy, restores its environment and runs one greedy episode. The input reader authenticates both ledgers, three float64 Parquets, the TYPE axis and lexical vocabulary. The native policy depends on importable rldec classes and its recorded feature paths.

Set `$Method = 'rldec'` and install the method environment. Use the Adapter recipe for `foodfrenzy` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Python = "$EnvRoot/rldec/Scripts/python.exe"
$PreviousPath = $env:PYTHONPATH
$env:PYTHONPATH = "$M/rldec"
try {
    & $Python -B "$M/rldec/scripts/run_cpu.py" run --package "$P" --out "$T/RL small" --config "$M/rldec/examples/small-cpu.json" --iterations 2
    if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
    & $Python -B "$M/rldec/scripts/run_cpu.py" check --package "$P" --out "$T/RL small"
} finally { $env:PYTHONPATH = $PreviousPath }
```

The Windows stack uses Ray 2.9.2, CPU Torch 2.2.2 and PyArrow 14.0.2 with explicit RLlib dependencies. The small config uses 64-step reports, warm-up 64, batch 32 and an uncontrolled seed. Training begins with fresh weights. The default CPU config uses 20 iterations, warm-up 1,000 and batch 512. The selected GPU scientific budget was 20,000 sampled transitions and 19,000 optimizer updates.

Read the training result, final checkpoint, `env_config.json`, `decomposition/decomposition.json` and `decomposition/logs.log` together. The two-iteration check recorded 128 samples and 64 gradient updates. Each greedy step before the last earns zero. The terminal reward sums structural and semantic block modularities on the saved feature axis. Both modularities are defined as zero for one occupied group. The launcher checks completed training episode means, learner TD errors, gradient norm, exact assignment coverage and the finite restored episode total. Group counts may vary with the uncontrolled seed. Only load trusted checkpoints. Fresh inference needs the corresponding readable features and environment class identities. The launcher implements no exact continuation of interrupted training.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
