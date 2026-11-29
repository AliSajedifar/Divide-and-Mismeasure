# Working on Baselines

The checkout is the execution unit. Root `run.py` handles `adapt` and `run`; the numerical imports are deferred until a family needs them. `adapter.build.adapt` checks the selected package metadata, `adapter.stream.ingest` spools selected native families through EOF, and the language reader projects observations onto the source axis. `common.contracts.validate_input` checks the normalized representation. `run_requests` constructs and hashes the request, executes the family, canonicalizes assignments, and writes a run and any successful partition. The small Python example uses the same Python entity/call/lexical reader with a separate, explicitly pinned 0.4.10 captured-package entry point. The direct Python selection in `adapter/build.py` still selects 0.4.7.

**Add a family.** Start with `TREATMENTS`, the grid, dependency/parameter record, default output mapping and algorithm branches in [run.py](../run.py). The CLI also validates where K, seeds and conditioning are legal. An algorithm receives validated data (or a prepared sparse matrix), plus its declared parameters; return one label per input entity in canonical order and a diagnostics dict. Declare optional dependencies only on the jobs that need them. Bind every behavior-affecting setting, runtime version and owned runtime source file (`runtime_files.json`). Reuse `make_partition` and `canonical_memberships`; labels must be integers or strings and cover unique U without overlap. The candidate digest covers the partition including request ID. The request digest binds input, code, versions, parameters and any explicit execution context. Paths to new output and elapsed time are outside direct request identity. Recomputing an allowlisted file's bytes changes the current code digest; preserve existing records. Trace `ContractError`, missing dependencies and channel failures to the actual run status. Leave a run record on algorithm/configuration failure and no successful partition. Extend `tests/test_contracts_algorithms.py` with a hand-solvable assignment and `tests/test_runner.py` with missing-input/identity checks. Add slots to `final5_run.make_slots` only for a new, separately identified experiment.

**Add a native language or producer.** Establish exact package members, hash/byte lengths, repository/producer identity, validated status, array presence and entity granularity first. The core path is `adapter/build.py::{check_metadata,finalize}`, `adapter/stream.py::{ingest,Store}` and `adapter/<language>.py::read(store,config,subject)`. Return ordered-capable entities, call channel, trace examples and details including `entity_unit`. Each unit has stable native/file IDs, a repository-relative physical path and lexical state/tokens. The normalizer sorts IDs and binds policy, artifact and population. Use `adapter.reduce` for owner mapping and distinct physical call sites. Qualified declared targets must join the exact native registry. Keep native exclusions and missingness. Never turn a missing record family into observed zero or a failed lexical extraction into an empty document. Supply helper resources under `adapter/helpers` and check the handshake. With captured-file Python, the example prep selects the parser's validated capture and reuses `python_operations.read` for original names and exact module owners. Use [reader fixtures](../tests/test_readers.py) for missing owners, empty inventories, path identity and scope; [operation fixtures](../evaluation/tests/test_operations.py) exercise native operation readback. Fixed native source segments can use [admitted-span preparation](../comparison/admitted_spans.py), which verifies segment hashes before selecting identifier occurrences.

For aligned experiments, [comparison/input_builder.py](../comparison/input_builder.py) verifies actual package members, builds a bijective axis in `axis`, projects keyed calls and operations, and checks canonical source IDs in `build`. A new axis needs a distinct population policy and reproducible mapping. [legacy5_native.py](../evaluation/legacy5_native.py) has a separate Java path: `project` selects the native records/extension, `operation_facts` joins explicit declarations, and `prepare` uses `adapter.java.read` and `java_operations.read`. Operation readers in `evaluation/readers` return operation rows, inventory per entity, metadata and traces. `evaluation.prepare.READERS`, `prepare_subject` and `evaluation.dependencies.reader_recipe` connect and bind operation readers; use exact byte spans, owner IDs, known/unknown inventory and explicit signature evidence. Declare unsupported mappings. Native Baseline result readback instead uses `evaluation.contracts.saved_partition`. Main-method parent formats have their own readers and holds in `evaluation.final5_parents.main_parent`.

**Add a metric or profile.** Begin with the executable evidence requirements, a stable metric ID, units/direction, denominator and two independent examples (a value and a missing/undefined boundary). The frozen seven-slot contract is in [final_contract.py](../evaluation/final_contract.py), including `KEYS`, `SLOTS`, `IDS`, `CONFIG` and `dispatch`. Kernels and extraction provenance live under `evaluation/final_vendor`. Add a separately versioned dispatcher/profile for a new definition, with separate code binding and cache namespace. Keep shared identity validation above dependency-local branches; classify malformed graph/signature facts locally when other metrics remain defined. Return `status`, `reason_code`, `value`, `raw_value`, `support`, metric ID and applicable flags, using JSON null for absent values. Extend the new profile's score readers, expected keys, serialization (finite JSON), origin/closure, direction map and report fields together. `final_io.code_binding` and `final5_run.origin` are separate binding recipes; one hashes a specified local file set, the other verifies loaded evaluator modules and the local kernel closure. `f03_cache.{save_score,load_score}` binds each score to candidate, evidence and evaluator and publishes the receipt last. Preserve the detail hash, exact membership and complete seven-key checks. In an extended repeated profile apply `final5_report.summarize` only to comparable series; add paired eligibility and independent expectations before displaying a new contrast. See [evaluation tests](../evaluation/tests/test_f02.py) and [kernel conventions](../evaluation/README.md#final-seven-metrics).


## Build optional lexical tools

Use CPython 3.14.2, Node 24.21.0 with npm, and JDK 21 with Maven. Build helper dependencies in an external work directory. These commands use the numerical environment and paths from the quickstart. For the Java classpath on Windows use a semicolon between entries.

```powershell
$Helpers = Join-Path $Work 'lexical tools'
Copy-Item -Recurse -LiteralPath "$Checkout/adapter/helpers" -Destination $Helpers
& mvn -B -f "$Helpers/java/pom.xml" compile dependency:copy-dependencies
& npm --prefix "$Helpers/javascript" ci --ignore-scripts --no-audit --no-fund
$TestConfig = Join-Path $Work 'test-config.json'
@{numeric_threads=1; python_lexical=$LexicalPython; java=(Get-Command java).Source; node=(Get-Command node).Source; babel_root="$Helpers/javascript"; java_classpath="$Helpers/java/target/classes;$Helpers/java/target/dependency/*"} | ConvertTo-Json | Set-Content -LiteralPath $TestConfig -Encoding utf8
```

## Run the focused tests

Use PowerShell 7. The regressions use standard-library unittest and independent fixtures. The four-language and Java transport checks consume actual helper responses. The reader test for a contradictory local target asserts an invalid diagnostic, suppressed call edges and preserved module text. A separate runner case checks the mapping of invalid and unavailable channels.

```powershell
$PreviousConfig = $env:BASELINE_TEST_CONFIG
Push-Location $Checkout
try {
    $env:BASELINE_TEST_CONFIG = $TestConfig
    & $Py -E -s -B -m unittest discover -s evaluation/tests -p test_f02.py -v
    & $Py -E -s -B -m unittest -v tests.test_contracts_algorithms tests.test_runner tests.test_readers tests.test_lexical_fixes evaluation.tests.test_final evaluation.tests.test_f03 evaluation.tests.test_legacy5
    & $Py -E -s -B -m unittest -v evaluation.tests.test_f04_json evaluation.tests.test_final5.Final5Tests.test_f04_receipt_hash_before_decode_and_strict_json
    & $Py -E -s -B -m unittest -v evaluation.tests.test_operations
    & $Py -E -s -B -m unittest -v tests.test_call_states
    & $Py -E -s -B -m unittest -v evaluation.tests.test_public_results
} finally {
    Pop-Location
    $env:BASELINE_TEST_CONFIG = $PreviousConfig
}
```

The integration launcher accepts an existing normalized language/project input tree, a new output tree and an external command log. It propagates failed subprocesses.

```powershell
$InputTree = Join-Path $Work 'integration inputs'
New-Item -ItemType Directory -Path "$InputTree/python/parcel" | Out-Null
Copy-Item -LiteralPath "$Prepared/input.json" -Destination "$InputTree/python/parcel/input.json"
& $Py -I -B "$Checkout/scripts/run_small_integrations.py" --projects python/parcel --input-root $InputTree --output-root "$Work/integration outputs" --record "$Work/integration commands.json"
```
