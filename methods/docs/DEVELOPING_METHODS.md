# Input, output and verification contracts

Adapter owns the treatment, emitted evidence, governed source bytes and ordered population. The Methods launcher checks member hashes, subject, treatment/version, terminal state, unit kind, canonical IDs and contiguous ordinals. It validates method-specific carriers against that axis. Caller paths resolve before a worker changes directory. Each ordinary invocation reserves a fresh output distinct from its input. Choose an external work directory or a child of `methods/runs`. Run and check accept the same locations. A failed worker leaves its diagnostics and exit code. Use a fresh output for a new invocation. Check an existing result against the same publication.

The method owns its objective, random stages, runtime and native serialization. For continuous integration or a new method, bind actual row identities, inputs and options, then compare the returned and serialized states. Preserve abstentions, overlaps, singleton layers, unoccupied labels, source-row multiplicity, nonconvergence and nonfinite diagnostics where the format allows them. Each profile names its own completion test. The selected scientific conditions have a separate [parameter profile](../profiles/selected-settings.json). Those conditions include different axes, objectives and training budgets.

Evaluation is a separate component. Its readers and benchmark intake require their own artifact roles, axes, applicability and provenance. This component performs native readback. The historical Core20, NativeJava6, Additional5 and PetClinicC0 controllers, non-Java file/module receivers, historical checkpoint replay and catalog intake are outside these seven Java publication launchers.

## Run focused checks

Prepare three FoodFrenzy packages with the [Adapter recipe](../examples/README.md). Set the environment variables below to their verified run directories and installed interpreters. The cause of a missing prerequisite is reported as a failure. The independent 1,858-byte reference is the original static HierDec FoodFrenzy native layer CSV. The test computes a fresh result before comparing it. The projections test also checks native label projection independently of the dataset.

```powershell
$env:HIERDEC_FOOD_PACKAGE = (Resolve-Path (Read-Host 'FoodFrenzy HierDec publication')).Path
$env:MO2OM_FOOD_PACKAGE = (Resolve-Path (Read-Host 'FoodFrenzy Mo2oM publication')).Path
$env:MONOEMBED_FOOD_PACKAGE = (Resolve-Path (Read-Host 'FoodFrenzy MonoEmbed publication')).Path
$env:HIERDEC_PYTHON = "$EnvRoot/hierdec/Scripts/python.exe"
$env:MO2OM_PYTHON = "$EnvRoot/mo2om/Scripts/python.exe"
$env:MO2OM_IMPLEMENTATION_ROOT = (Resolve-Path -LiteralPath (Read-Host 'Authorized adapted Mo2oM implementation')).Path
$env:DCP_IMPLEMENTATION_ROOT = (Resolve-Path -LiteralPath (Read-Host 'Authorized adapted DCP implementation')).Path
$env:MO2OM_MODEL = (Resolve-Path (Read-Host 'Verified UniXcoder directory')).Path
py -3.11 -B "$M/scripts/tests/test_project_routes.py" -v
& "$EnvRoot/msextractor/Scripts/python.exe" -I -B "$M/msextractor/tests/test_similarity.py"
& "$EnvRoot/rldec/Scripts/python.exe" -I -B "$M/rldec/tests/check_restored_reward.py" "$T/RL small/training"
py -3.11 -B "$M/monoembed/tests/test_transport.py" -v
py -3.11 -B "$M/data-centric/tests/test_layer_merge.py" -v
$env:NLTK_DATA = (Resolve-Path (Read-Host 'Pinned MAGNET nltk_data directory')).Path
& "$EnvRoot/magnet/Scripts/python.exe" -B "$M/magnet/tests/check_lexical_boundary.py"
Push-Location "$M/hierdec"
try { & $env:HIERDEC_PYTHON -B -m unittest discover -s tests -p test_abstractAnalysis.py } finally { Pop-Location }
```

The five cross-method tests cover outside-root invocation with spaces, exact CSV and collision behavior, damaged/missing input, output isolation, real JVM failure propagation and rejection of a valid upload presented as a hosted return. The three hosted transport tests check changed and unmanifested members, committed-row restoration and producer conflicts, and exclusive writer ownership. The lexical check uses eight identifier triples from the Sismics Docs and Apache Roller Adapter axes plus a method-only sibling. It exercises token provenance without a model fit.

For a container source change, regenerate its declared file inventory and Docker allowlist with `python -B scripts/source_inventory.py generate hierdec` from this component, substituting the method name. Review the diff and run `check` in place of `generate`. Preserve native module names used by serialized policies and preserve the independent oracle when relocating code. Extend package formats through the owning Adapter and downstream reader contracts.
