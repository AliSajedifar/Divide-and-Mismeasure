# Mono2Micro Methods

Use seven method interfaces with their supported Java Adapter projections. Five routes include the method code or hosted payload. Fresh Mo2oM and DCP runs require operator-supplied adapted implementations. Each launcher verifies its input publication, reserves a new output directory and reads the method's native serialization. Use a separate Python environment for each numerical stack.

| Method | Input | Native output |
| --- | --- | --- |
| [HierDec](docs/methods/hierdec.md) | Ordered class dependency and TF-IDF arrays | Every DBSCAN layer and its ordered atoms |
| [MSExtractor](docs/methods/msextractor.md) | Class calls and TF-IDF Parquets | Evolutionary representative, settings and generations |
| [Mo2oM](docs/methods/mo2om.md) | Governed aggregate Java source and external Mo2oM worker | Scanner-ordered membership lists with overlap and abstention |
| [RLDec](docs/methods/rldec.md) | Ordered interactions, similarity and lexical features | Checkpoint, restored policy and final greedy partition |
| [MAGNET](docs/methods/magnet.md) | Executable FRDG, owners, directed occurrences and documents | Graph features, soft and hard candidates and selected groups |
| [DCP](docs/methods/data-centric.md) | Emitted ORM schema, byte-preserving Java source view and external DCP worker | Table clusters, extraction trace and grouped source records |
| [MonoEmbed](docs/methods/monoembed.md) | Ordered Java type documents | L4 upload notebook and payload, then raw vectors and AP return after hosted execution |

## Run the Ticket Monster starter

Start PowerShell in this Methods directory. The following commands set up the HierDec environment and run the complete sealed starter from its parent directory. Choose a fresh output for another run. The remaining profiles use the same `$M`, `$EnvRoot` and `$T`.

```powershell
$M = (Resolve-Path .).Path
$EnvRoot = Join-Path $env:LOCALAPPDATA 'm2m-method-environments'
$T = Join-Path $env:TEMP ('Mono2Micro runs ' + [guid]::NewGuid())
Set-Location -LiteralPath (Split-Path $M)
py -3.11 -m venv "$EnvRoot/hierdec"
$Python = "$EnvRoot/hierdec/Scripts/python.exe"
& $Python -m pip install -r "$M/hierdec/requirements-windows.txt"
& $Python -m pip check
$P = "$M/examples/adapter-publications/java/hierdec/ticket-monster/package"
& $Python -B "$M/hierdec/scripts/run_static.py" run --package "$P" --out "$T/Ticket starter"
& $Python -B "$M/hierdec/scripts/run_static.py" check --package "$P" --out "$T/Ticket starter"
```

The starter has 83 ordered TYPEs. The producer performed full semantic verification against the selected Parser publication before export. The sealed execution record records the producer machine and paths as provenance. Methods reads the packaged carriers by relative name and checks their hashes. [Example provenance and preparation](examples/README.md)

For another subject, use the publisher's emitted package or run the Adapter recipe. A raw checkout alone cannot supply the declared ordering, transformation losses and source evidence. The six local routes and hosted preparation have separate verification scopes. A successful local readback preserves the method's native result, including a partial assignment, an empty selection or a nonfinite diagnostic where applicable. [Developer contracts](docs/DEVELOPING_METHODS.md) · [Layout and setup](docs/METHODS_LAYOUT.md) · [Attribution and terms](NOTICES.md)

Project-owned support code and documentation use Apache-2.0. Each bundled worker retains the terms identified in the notices.
