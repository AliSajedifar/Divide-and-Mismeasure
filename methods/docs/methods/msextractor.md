# MSExtractor

MSExtractor forms a partition of the ordered class axis from normalized, symmetrized calls and TF-IDF row dot products. The package reader checks both Parquet row axes and the vocabulary order. The local analyzer uses the native all-public visibility fallback when explicit visibility is unavailable.

Set `$Method = 'msextractor'` and install the method environment. Use the Adapter recipe for `foodfrenzy` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Python = "$EnvRoot/msextractor/Scripts/python.exe"
$PreviousWorkers = $env:MSEXTRACTOR_POOL_WORKERS
$env:MSEXTRACTOR_POOL_WORKERS = '2'
try {
    & $Python -B "$M/msextractor/scripts/run_search.py" run --package "$P" --out "$T/Search one" --config "$M/msextractor/examples/small.json"
    if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
    & $Python -B "$M/msextractor/scripts/run_search.py" check --package "$P" --out "$T/Search one"
} finally { $env:MSEXTRACTOR_POOL_WORKERS = $PreviousWorkers }
```

The bounded config uses seed 0, capacity 5, 20 generations and population 100. Read `native/<subject>/<run>/decomposition.json`, `hyperparams.json` and `logbook.json`. Readback requires the complete generation sequence from zero, the expected population and exact membership of the input atoms. Readback also checks all three objectives in every recorded generation statistic. The small example returned five groups covering 23 atoms. Structural similarity averages the incoming-call fractions over supported directions. Two endpoints with no incoming calls contribute zero.

With no config the ordinary launcher uses capacity 7, 2,000 generations and an unset seed. The selected scientific condition derives capacity from the population and uses four workers, repeat seeds, crossover 0.3, mutation 0.5 and attribute mutation 0.09. Fitness-v4 uses weights (1, −1, −1), alpha 0.5 and minimum occupied group size 2.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
