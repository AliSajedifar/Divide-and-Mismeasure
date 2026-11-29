# HierDec

The static branch merges a published descriptor with the native defaults. Ordered structural N×N and semantic N×V arrays share the TYPE axis. HierDec projects the call matrix through successive clusters, averages semantic vectors and applies DBSCAN to a precomputed distance.

Set `$Method = 'hierdec'` and install the method environment. Use the Adapter recipe for `foodfrenzy` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Python = "$EnvRoot/hierdec/Scripts/python.exe"
& $Python -B "$M/hierdec/scripts/run_static.py" run --package "$P" --out "$T/Hierarchy one"
if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
& $Python -B "$M/hierdec/scripts/run_static.py" check --package "$P" --out "$T/Hierarchy one"
```

The static settings use an epsilon ceiling of 0.65, step 0.05, min_samples 2, mean semantic aggregation and include_outliers=false. Each layer can retain singleton labels. Read `logs/<subject>/hierDec_<subject>/layers.csv` and `experiment_metadata.json`. The initial row contains one label per atom in axis order. The final row is the representative.

FoodFrenzy produced 14 layers over 23 atoms and matched the independent 1,858-byte CSV exactly. A separate Personal Finance run produced 14 layers over 87 atoms. A fresh Python 3.11 environment installed the host lock, passed pip check and ran the bundled Ticket Monster starter through both actions (14 layers, 83 atoms). Dynamic traces are outside the demonstrated route.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
