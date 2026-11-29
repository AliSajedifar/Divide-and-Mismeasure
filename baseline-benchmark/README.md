# Microservice Decomposition Baseline Benchmark

An independent benchmark package with language adapters, five baseline families, native-result validation, and a dedicated evaluation pipeline.

Start from compatible Java, JavaScript, Go or Python parser output. The benchmark prepares a fixed entity population, constructs service partitions, rereads the native assignments, computes seven local metrics, and verifies score receipts before writing a CSV. The Parcel quickstart starts from supplied native output. The Tide walkthrough starts from four Python source modules.

| Task | Guide |
| --- | --- |
| Parse your own source, run Tide, configure tools or select families and parents | [Usage and family profiles](docs/USAGE.md) |
| Understand metric values, coverage, undefined results and readback | [Evaluation](evaluation/README.md) |
| Add a family, adapter or metric and run regressions | [Development](docs/DEVELOPMENT.md) |
| Understand the code, examples and upstream terms | [Notices](NOTICE.md) |

## Independent quickstart (Windows PowerShell)

Run these two blocks in the same PowerShell 7 session from any directory. Select the repository’s **`baseline-benchmark` directory** as `$Checkout`, an existing CPython 3.13.11 x64 executable for numerical work, an existing CPython 3.14.2 x64 executable for the Python lexical helper, and a new external output directory. Windows 11 x64 and these interpreters were exercised. The checkout has no distribution build metadata or declared cross-platform Python version range. The lexical helper enforces 3.14.2. The included three-module Parcel example already contains validated parser output for the authored sources.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Checkout = (Resolve-Path -LiteralPath (Read-Host 'Baselines checkout')).Path
$BasePython = (Resolve-Path -LiteralPath (Read-Host 'Numerical base python.exe')).Path
$LexicalPython = (Resolve-Path -LiteralPath (Read-Host 'CPython 3.14.2 python.exe')).Path
$Work = [IO.Path]::GetFullPath((Read-Host 'New external work directory'))
if (Test-Path -LiteralPath $Work) { throw 'Choose a new work directory' }
New-Item -ItemType Directory -Path $Work | Out-Null
$EnvDir = Join-Path $Work 'baseline env'
& $BasePython -I -B -m venv $EnvDir
$Py = Join-Path $EnvDir 'Scripts/python.exe'
& $Py -I -B -m pip install -r "$Checkout/requirements.lock"
& $Py -I -B -m pip check
```

```powershell
$Package = Join-Path $Checkout 'examples/parcel/package'
$Prepared = Join-Path $Work 'parcel prepared'
$Results = Join-Path $Work 'parcel results'
& $Py -I -B "$Checkout/scripts/prepare_python_example.py" --package $Package --project parcel --python-lexical $LexicalPython --output $Prepared
& $Py -I -B "$Checkout/scripts/run_example.py" --prepared $Prepared --output $Results
& $Py -I -B "$Checkout/scripts/report_example.py" --results "$Results/results.json" --output "$Work/parcel report.csv"
```

Open `parcel report.csv` for the 35 single-run rows. Under `parcel prepared` are the normalized `input.json`, native-derived `evidence.json`, intake spool and adapter report. Under `parcel results`, `native/` holds assignments and run receipts, `metrics/` holds seven-metric details and completion receipts, and `results.json` selects them by path and hash. Run the last command with a new CSV filename for saved-result readback. For readback after moving the checkout or outputs, follow [Reporting a relocated result](docs/USAGE.md#reporting-a-relocated-result). The new example uses the same local metric dispatcher as other prepared inputs. Parcel supplies its own declared-call graph and Python operation evidence.

For a second project, fresh parsing, direct commands and parameter choices, see [Usage and family profiles](docs/USAGE.md). For the independent Parcel expectations and seven metric definitions, see [Local Evaluation](evaluation/README.md#final-seven-metrics). For extension recipes and exact test commands, see [Development](docs/DEVELOPMENT.md).


## Language tools and native inputs

The numerical lock is sufficient for normalized inputs. CPython 3.14.2 runs the Python lexical helper. Tide also uses the separate parser and its hash-locked dependencies. Java uses the local JDT/Gson worker and JDK 21. JavaScript uses the locked Babel parser and Node 24.21.0. Go consumes emitted identifier occurrences. The development guide gives the worker setup for fixture checks. The fresh-source demonstration covers Python. Java, JavaScript and Go have fixture evidence.

## Scientific definitions and boundaries

Java units are admitted production source-backed TYPEs, including nested/local/anonymous types. JavaScript units are exact frozen REQUIRED_NATIVE_SOURCE physical files, including containers with no program. Go units are all SELECTED original .go files. Python units are PARSED non-RESOLUTION_ONLY MODULEs, retaining TEST and other admitted roles.

Calls are qualified local declarations from the language's single selected carrier. Native uncertainty excludes individual calls. Under call-channel-state-v1.1 a malformed claimed-local join invalidates the call channel and retains a sound population. Counts retain directed/self calls and distinct physical sites. Leiden uses binary directed existence and undirected reciprocity weights 1/2, removes optimization self-loops and appends singleton isolates. A complete empty graph is valid and degenerate.

Text uses identifier occurrences, split at underscore/digit/case/acronym boundaries, lowercased without Unicode normalization; fixed hard keyword sets and one-character pieces are removed. Import/package declarations, comments, literal contents and synthetic wrappers are excluded. Java uses JDT SimpleName with innermost TYPE ownership. Python syntax-checks before tokenize and preserves interpolated expressions. Go uses native IDENTIFIER occurrences. JavaScript reparses only admitted captured regions/maps and deduplicates original physical tokens across qualified contexts. JSX opening component references and expression identifiers count; closing-tag mirrors and markup do not.

Text states distinguish observed empty, nonempty, partial and unavailable. Proven markup-only containers can be observed empty while deferred surface limitations remain separate. Unsupported/missing admitted code does not become an empty document. Any unavailable row prevents TFIDF-KM-ID on the full U. Partial known observations are retained and flagged. TF-IDF uses float64 sparse counts, sublinear TF, smoothed IDF, L2 normalization and the full input vocabulary; KMeans uses explicit k-means++, 10 initializations, Lloyd, 300 iterations and tolerance 1e-4. Zero/duplicate rows are retained and actual occupied K is reported without repair.

Lexical extraction follows `identifier-occurrences-v1`. The Python v2 helper indexes only LF boundaries after its existing CR/CRLF normalization, preserving original-byte coordinates for literal U+2028/form-feed characters. The Babel v2 helper includes lowercase JSX member receivers while excluding bare markup and closing-tag mirrors. JavaScript authored tokens crossing synthetic glue, disconnected physical spans or incomplete coverage are omitted with `authored_mapping_loss:<reason>` and per-reason `mapping_loss_counts`; the scanned unit is partial and later valid tokens are retained. Counts describe helper identifier observations before context deduplication. Wholly synthetic tokens remain ordinary exclusions; missing/unusable required maps remain unavailable. New adapter reports record the explicit runtime-source/lock `adapter_code_digest`.

The native reader uses one hashed event pass with EOF completion. JS extensions, source maps, contexts and forward references are joined from compact ordinal-tagged scratch, then reduced by physical file. Candidate universes and unselected arrays are never constructed. Necessary compact indexes and the largest scalar/file still consume memory: this is not a constant-memory or Obojobo scalability claim.
