# Mo2oM

The Java scanner reads the governed OneFileSource.java with JavaParser, then computes structural features and UniXcoder embeddings. Two native NOCD fits run in semantic then structural order. The result can contain several memberships for one scanner row, or [-1] for abstention.

The worker is external. Only existing authorized holders can currently supply the benchmark-adapted files from the Mo2oM lineage at revision `a1c870ce19b4755b0bf343e2d9145bd5a0920185`. A pristine checkout has different bytes. The launcher verifies all 26 files against the [implementation manifest](../../mo2om/config/implementation.json).

Set `$Method = 'mo2om'` and install the method environment. Use the Adapter recipe for `foodfrenzy` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Impl = (Resolve-Path -LiteralPath (Read-Host 'Authorized Mo2oM adapted implementation directory')).Path
$Python = "$EnvRoot/mo2om/Scripts/python.exe"
$Model = "$M/mo2om/resources/unixcoder-base-5604afdc964f6c53782a6813140ade5216b99006"
& $Python -I -B "$M/mo2om/scripts/verify_implementation.py" "$Impl"
if ($LASTEXITCODE -ne 0) { throw 'Mo2oM implementation binding failed' }
& $Python -B "$M/mo2om/scripts/prepare_model.py" --dest "$Model"
if ($LASTEXITCODE -ne 0) { throw 'UniXcoder setup failed' }
& $Python -B "$M/mo2om/scripts/run_java.py" run --package "$P" --out "$T/NOCD small" --model "$Model" --implementation-root "$Impl"
if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
& $Python -B "$M/mo2om/scripts/run_java.py" check --package "$P" --out "$T/NOCD small"
```

Supply the pinned benchmark-adapted Mo2oM runtime in its original relative directory layout, including both JavaParser scanner sources, the two JARs, NOCD and UniXcoder. The launcher checks its files before execution. The upstream revision identifies provenance. The required file hashes identify the adapted runtime. Saved-output `check` works without the external worker or model. The launcher authenticates six model files by length and SHA-256. Supply a dedicated directory containing only this pinned snapshot. Keep JDK 21 on PATH. The external scanner uses JavaParser 3.25.5-SNAPSHOT and JSON-java 20230618 JARs. The manifest identifies the Microsoft model and its revision. Encoding uses encoder-only mode and a 512-token limit. [Model manifest](../../mo2om/config/model.json) · [External implementation files and hashes](../../mo2om/config/implementation.json)

The ordinary example uses K=3, semantic weight 0.5 and threshold 0.4, with four CPU threads and two sampler workers. Read `native/classes.json` and `output.json` in scanner insertion order. The fresh run had 23 rows, five overlapping and eight abstaining. Simple-name collisions and scanner omissions limit comparisons with Adapter canonical TYPEs. The selected adapted scientific condition used alpha 0.8, threshold 0.2, a repeat initialization and a population-derived K.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
