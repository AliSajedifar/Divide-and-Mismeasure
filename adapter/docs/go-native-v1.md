# Go native Adapter profile v1

This checkout provides `M2M_GO_ADAPTER_V1` for all seven retained methods. It emits explicit file-based Go adaptations for RLDec, Mo2oM, MSExtractor, static HierDec and MonoEmbed, and an operation graph/document ablation for MAGNET. Native-only Data-Centric produces a verified unmet-input outcome after inspecting source/tag/import evidence. It does not emit a database input.

The implemented contract is `configs/go-adapter-v1.json`, the Go envelope schema, and each package's `consumer-input-contract.json`. Java schemas, numerical defaults and completed Java packages remain separate. The earlier `core/go_native.py` prototype is retained as historical implementation context; public `go-native-v1` dispatch now uses `go_adapter`.

## A project of your own

Continue in the [README installation session](../README.md#install-and-run-the-go-example). Keep the original parser source, Java receipt/classes, jars, native directory and the installed environment available. Absolute paths in the build report bind that particular build. Moving it calls for a new report from the parser. If you already have a valid four-member bundle, set `$OwnNative` to that directory and start at the second block.

For fresh production, use the pinned parser's supported Windows/WSL workflow. Prepare its locked extractor dependencies and those of your selected module using its [Go setup instructions](https://github.com/AliSajedifar/loss-aware-parsers/blob/a533ff4ada36842372e0e6e9e56c11368e44b3ef/go/docs/USAGE.md). Select one module with `go.mod`, outside the run destination. The commands below use production packages with tests, workspace selection and cgo disabled. Give the repository and source revision honest names. A local snapshot label is accepted and the parser binds the inventoried bytes. Enter the existing WSL distribution and absolute **Linux** SDK/cache paths. The SDK must report Go 1.27.1 linux/amd64.

```powershell
$Source = (Resolve-Path -LiteralPath (Read-Host 'Directory containing the project go.mod')).Path
$Repository = Read-Host 'Repository identity'
$Revision = Read-Host 'Selected revision or local snapshot label'
$Distro = Read-Host 'Existing WSL distribution'
$GoRoot = Read-Host 'Linux path to Go 1.27.1 SDK'
$ModCache = Read-Host 'Linux path to prepared module cache'
$BuildCache = Read-Host 'Linux path to writable build cache'
$Capture = Join-Path $Work 'own capture'
$OwnNative = Join-Path $Capture 'native'
& {
    $PSNativeCommandUseErrorActionPreference = $false
    & $Python -B "$Parser/scripts/run_project.py" $Source $Capture --repository $Repository --revision $Revision --distribution $Distro --go-root $GoRoot --go-mod-cache $ModCache --go-build-cache $BuildCache
    if ($LASTEXITCODE -notin 0,3) { throw "Parser failed. Inspect $Capture/execution.json" }
}
& $Python -B "$Parser/scripts/verified_java.py" validate $OwnNative
Get-Content -LiteralPath "$OwnNative/complete.json"
```

The runner returns 0 for VALID/COMPLETE and 3 for VALID/PARTIAL. Its execution record includes the extractor revision and stage commands. A native package with an unresolved call can validate structurally. This Adapter profile publishes a verified refusal for a PARTIAL context. The Go package supplies its own inventoried source bytes. Other routes can require external source caches or release trees.

```powershell
$OwnConfig = 'own config.json'
@{native_validator_build='validator-build.json'; java_executable=(Get-Command java -CommandType Application | Select-Object -First 1).Source} | ConvertTo-Json | Set-Content -LiteralPath $OwnConfig -Encoding utf8NoBOM
$Own = (& $Cli adapt --input-root $OwnNative --output-root 'own result' --method monoembed --input-mode go-native-v1 --subject own-project --config-json $OwnConfig | Select-Object -Last 1) | ConvertFrom-Json
& $Cli inspect-go --run-root $Own.run_root --input-root $OwnNative --config-json $OwnConfig
```

For a document preview add `--source-path` and an exact native repository-relative file path to the readback command. One example uses module `example.invalid/shelf`, revision label `authored-v1`, and one source file `shelf.go` declaring `Label` and `Display`. The call in `Display` resolves to the declaration of `Label`. Its single emitted document spans the full source file.

## Configuration and path rules

| File or field | Required, type and default | Resolution and effect | Failure |
|---|---|---|---|
| `adapt --input-mode`, `--method` | Mode defaults to `export-v1`. Go requires `go-native-v1`. Method is one of the seven explicit keys. | Selects intake and scientific treatment. The Go registry is `configs/go-adapter-v1.json` under the checkout or the installed data prefix. | Unknown mode/key fails argument parsing. |
| `--input-root`, `--subject`, `--output-root` | Required directory, single path component, directory. | Relative paths use the caller's working directory. The four native files must be the complete directory membership. Supply a fresh run root outside the input. Outputs appear under `outputs/<method>/<subject>/<producer-digest-prefix>`. | Linked, changed, missing or unexpected members, an occupied subject workspace or failed native validation stop the run. |
| `--config-json` | Inline JSON object or path to UTF-8 JSON. Omission gives an empty object. | An existing file takes precedence over inline parsing. Relative settings inside it also use the caller's directory. There is no config-directory rebasing. | An array, unknown Go key or absent validator selection fails with exit 2. |
| `native_validator_build` | String path. Select exactly one of this and `native_validator_identity`. | Trusted output of the pinned parser's `verified_java.py build`. Its receipt, compiler/source binding, complete class hash map and jar hashes are rechecked. | A different receipt, changed class/jar, or inconsistent source/classpath fails closed. |
| `java_executable` | Optional executable path with the build report. Defaults to the first `java` on PATH. | Explicit value takes precedence. The executable must report Java 21. The Adapter binds its actual SHA-256. | Missing executable, different bytes or wrong Java version fails. |
| `native_validator_identity` | String path to an existing exact Adapter validator identity. | Historical/configured path selects receipt, classpath, Java and binding together. Use the historical identity only with its original dependencies. | A missing original receipt or changed class/jar fails. A runtime override conflicts with this setting. |
| `database_mode` | Optional string, sole value and default `native-only`. | Keeps database interpretation within the native profile. | `supplement` and other values are refused. |
| Input scope, source, mappings, partial policy | Fixed in `go_adapter/contracts.py:SETTINGS`, `projection.py:Projection`, and independent `verify.py:Expected`. | Active authored production files, parsed, selected, with nonblank declarations, yield file units. Physical file ownership governs document mapping. MAGNET uses operation units. Unknown selected scope and PARTIAL block emission. | Exclusions and unmeasured runtime targets remain in the ledgers. New scientific settings require a separately validated profile. |

The regular wheel installs the Go registry, Go envelope schema, shared schemas, V3 registries/profile and both lockfiles through setuptools data files. Go producer records resolve logical `src/m2m_adapters/...` paths to the executing package and hash the files there. Wheel installations have null checkout Git annotations. A source checkout can report HEAD and worktree status. The scientific digest binds measured file, runtime and validator bytes in both layouts.

## Reading a Go MonoEmbed package

| Members | How to use them |
|---|---|
| `monoembed-input.json`, `unit-documents.jsonl` | Loader contract and ordered exact file documents. Join by `unit_id` and retain the ordinal, including files with no lexical features. The runner owns tokenization, pooling, embeddings and clustering. |
| `units.json`, `entity-order-manifest.json`, `entity-to-unit.jsonl` | Admission/exclusion, aliases and ordered candidate/emitted axes. Each mapped declaration retains its native ID, native JSON pointer, owner and physical file. |
| `fact-dispositions.jsonl`, `parser-native-mapping-ledger.json` | Per-fact treatment and reverse pointers into bound native evidence. MonoEmbed consumes text. Calls and ownership remain inspectable evidence. |
| `coverage-summary.json`, `adapter-loss-ledger.json`, `requirement-status.json` | Population-specific counts, exclusions, missing evidence, unknown denominators and terminal effects. A null runtime count means unknown. |
| `run-manifest.json`, `transformation-manifest.json`, `consumer-input-contract.json` | Full membership, input bindings, producer, treatment, source settings and receiving rules. Read `terminal` before selecting files. |
| `execution-record.json`, `checksums.sha256`, `package-checksums.sha256` | Execution boundary and runtime. The scientific ledger excludes execution metadata and both ledgers. The full ledger includes the execution record and scientific ledger. |

`inspect-go` validates the native input again, checks current producer/runtime bindings, verifies the sealed membership, then reconstructs the chosen method with `Expected`. A changed document or ledger fails readback. An invalid input or missing prerequisite makes `adapt` exit 2. A successfully verified unsupported Go terminal exits 0 with `structured-failure.json` and no method input. Core Java, JavaScript, Python, and the selected Go DCP successors have distinct receiving contracts.


## Validator identity

The public parser source build supports new runs. Exact replay of the historical validator additionally requires the original build receipt and class tree. A new build has its own identity. The standalone [Go syntax helper](../tools/go_dcp_syntax.go) uses the Go standard library for source-backed DCP analysis. Supplemental XORM or endpoint verification also requires the selected schema evidence and authenticated original producer map.
