# Running a project and interpreting the five baselines

The [quickstart](../README.md#independent-quickstart-windows-powershell) uses one numerical environment and a separate Python lexical interpreter. Its three commands prepare a complete native package, execute and evaluate the five partitions, then independently read back assignments and scores. Output directories must be new. If a job fails, inspect its run record and start a corrected attempt under another name.

## From your Python source to a result

The included Parcel package is parser-produced from [these three sources](../examples/parcel/source/). Its validation report binds the bundle. You can use any complete, validated captured-file package from the demonstrated Python producer. Preparation reads the saved validation and byte bindings. To generate and independently validate new native evidence, use a disposable copy of the Python module of the parser repository at revision `a533ff4ada36842372e0e6e9e56c11368e44b3ef`. The producer is `m2m-python-parser-0.4.10-bounded-call-provenance` with contract `m2m-common-semantic-1.1`. Its output must be under that copy's `wp1_artifacts`. [Parser source at the exercised revision](https://github.com/AliSajedifar/loss-aware-parsers/tree/a533ff4ada36842372e0e6e9e56c11368e44b3ef/python)

Continue in the quickstart session. Use a new parser copy destination. The paths below demonstrate the distinct Tide project. Substitute your own source root, repository identity, explicit file roles and repository-relative filenames. The parser captures current bytes. It assigns native file, module, and declaration IDs. Pass a simple project name consistently to Baselines. No manually assigned service labels or entity IDs are required.

```powershell
$ParserRepo = (Resolve-Path -LiteralPath (Read-Host 'Local parser Git checkout containing python/')).Path
$Source = (Resolve-Path -LiteralPath "$Checkout/examples/tide/source").Path
$ParserCopy = Join-Path $Work 'parser copy'
$Revision = 'a533ff4ada36842372e0e6e9e56c11368e44b3ef'
git --no-optional-locks -C $ParserRepo archive --format=zip "--output=$Work/parser.zip" $Revision -- python/wp1.py python/src python/scripts/prepare_capture.py python/scripts/read_package.py python/requirements-wp1.txt
Expand-Archive -LiteralPath "$Work/parser.zip" -DestinationPath $ParserCopy
$Parser = Join-Path $ParserCopy 'python'
& $LexicalPython -I -B -m venv "$Work/parser env"
$ParserPy = Join-Path $Work 'parser env/Scripts/python.exe'
& $ParserPy -I -B -m pip install --require-hashes -r "$Parser/requirements-wp1.txt"
& $ParserPy -I -B -m pip check
$Attempt = Join-Path $Parser 'wp1_artifacts/tide'
New-Item -ItemType Directory -Path $Attempt | Out-Null
& $ParserPy -I -B "$Parser/scripts/prepare_capture.py" --source-root $Source --repository 'example:tide' --file APPLICATION coast/chart.py --file APPLICATION coast/gauge.py --file APPLICATION forecast.py --file APPLICATION harbor.py --output "$Attempt/capture.json"
& $ParserPy -I -B "$Parser/wp1.py" --input "$Attempt/capture.json" --output "$Attempt/package"
& $ParserPy -I -B "$Parser/scripts/read_package.py" --input "$Attempt/package"
& $Py -I -B "$Checkout/scripts/prepare_python_example.py" --package "$Attempt/package" --project tide --python-lexical $LexicalPython --output "$Work/tide prepared"
& $Py -I -B "$Checkout/scripts/run_example.py" --prepared "$Work/tide prepared" --output "$Work/tide results"
& $Py -I -B "$Checkout/scripts/report_example.py" --results "$Work/tide results/results.json" --output "$Work/tide report.csv"
```

The Python preparation command is a small-package route. It reads the full native JSON for envelope checks, binds both manifest members, checks the bundle hash in the validation report, the producer, capture mode, validated scope and required record arrays. It then runs the existing streaming intake and Python readers. Present empty arrays can supply zero observations. A missing array, failed validation, changed bytes or unsupported producer stops preparation. Use the producer's independent reader on externally supplied packages. The Baseline manifest check establishes consistency with the supplied receipt, not authorship.

The demonstration retains PARSED, non-RESOLUTION_ONLY MODULEs, including TEST when supplied. It takes declared local calls from qualified relations, deduplicates physical sites and preserves unknown-target exclusions. Operations use original byte spans and module ownership. The selected Python operation reader does not export signature atoms. The Evaluation records unknown structure. Partial parser coverage, other Python releases and other native languages are outside this small-package entry point. The original four `run.py adapt` routes and comparison-specific projected axes have separate selection rules.

## Reporting a relocated result

Keep the original `results.json`, its native run and partition files, the ORG donor completion record, each metric detail with its neighboring `.complete.json` receipt, and the prepared `input.json` and `evidence.json`. Copying the whole results and prepared directories preserves their layout. Use the same bound evaluator implementation and resources.

Pass the absolute producer root and its new directory to `--relocate`. The following command assumes the prepared and results directories moved together. Supply separate pairs for directories that moved independently. The most specific matching root wins. Unmapped files are read at their recorded locations.

```powershell
& $Py -I -B "$Checkout/scripts/report_example.py" --results "$Work/parcel results/results.json" --output "$Work/relocated.csv" --relocate $OldCheckout $Checkout --relocate $OldWork $Work
```

The reader verifies the original evaluator ID and matches every recorded source file to the local manifest, including its byte length and SHA-256. The saved candidate, evidence and evaluator IDs stay in the score receipts. Report generation reads those receipts and the native assignments without rerunning a family or metric.

## Options and configuration

| Field or option | Owner, accepted value and default | Resolution and diagnostic |
|---|---|---|
| Example `--package`, `--project`, `--python-lexical`, `--output` | User supplies the three-member directory, simple ASCII project name starting with a letter/digit, interpreter executable, new output directory. All required. | Paths resolve from the caller. Missing file, digest mismatch, unsupported producer or failed helper handshake gives a nonzero exit. Failed attempts may leave diagnostic output. |
| Example `--prepared`, `--results`, report `--output` | User supplies prepared directory, selected `results.json`, or new CSV file as appropriate. | Relative to caller. A missing bound run, changed partition/metric bytes, missing proof or occupied destination stops execution/readback. |
| Root `run.py --config FILE` | Runtime YAML; defaults to checkout `config.yaml`. `numeric_threads` must equal 1. The portable defaults are command names. | Place before `adapt` or `run`. An explicit path is relative to the caller. Use an absolute executable in a user-owned config. |
| `python_lexical`, `node`, `java` | Lexical runtime executable for the corresponding language. The Python helper requires 3.14.2. Go has no external lexical helper. | Read by `adapter.lexical.Helper`. Helper sources/classpath resolve inside the checkout. Start/handshake failures can leave a usable population with unavailable text. |
| `adapt --language --project --subjects` | Exactly one matching subject locator. Languages java/javascript/go/python. The default checkout registry has no subjects. Supply a locator with a `subjects` array and one matching row. | CLI paths and embedded relative locator paths use the process cwd. Prefer absolute `package_root`, `native_path`, and JS `frozen_inventory`. The locator supplies `repository`, `cohort`, `revision`, `producer`, `expected_sha256`, `expected_bytes`; metadata checks are language-specific. Mismatches produce an adapter failure or selection error. |
| `run --input --treatments` | Required normalized JSON and one or more of the five names below. | Input resolves from caller. Schema, content hash, canonical ID order, call endpoints/counts and row states are validated before requesting a partition. Unknown names are rejected. |
| `run --k`, `--seeds` | Explicit integer lists. K in 1..N for TF-IDF/balanced; seed in 0..2147483647 for stochastic requests. No implicit seed or K for a required parameter. ORG needs neither. | Values enter request identity. Invalid ranges yield `invalid_configuration`; incompatible option combinations fail at argument parsing. K × seed applies only to K-based families. |
| `run --conditioning` | For direct RAND-SIZE, a bound complete hard Baseline or common comparison candidate. | Caller-relative file. Candidate hash, input/population/artifact IDs, labels, uniqueness and exact coverage are checked. Missing/mismatched parent fails that request. |
| Root `--output` after subcommand | Optional user destination. Adapt defaults to checkout `inputs/language/project` with its spool inside that output. Direct runs default to family-specific output trees. | With explicit direct-run output the path is `output/TREATMENT/request-id-prefix`. Existing request directories are rejected. Python example uses its own new spool/output tree. |
| `runtime_files.json`, dependency locks and selected plan/index files | Maintainer-owned identity resources and frozen scientific records. | Paths in the runtime allowlist resolve at checkout root. Missing resource fails hashing. Dependency versions, Python version and code digest enter direct request identity. |

The runtime identity hashes the explicitly listed files, including the portable configuration and the empty default subject registry. Preserve the allowlisted files when moving the source checkout. The examples accept the lexical interpreter as an explicit option.

## Family profiles

The common output is a complete, disjoint hard partition of the canonical source IDs, with one assignment per entity. Successful and valid-degenerate results keep actual occupied K, cluster sizes, seed, diagnostics and the request/candidate IDs. Canonical integer labels start at zero in smallest-member order. A failed request writes a run status/reason without a partition. The direct CLI returns nonzero if any request fails. Compare only like populations, evidence, units and policies. See [Evaluation](../evaluation/README.md#final-seven-metrics).

| Family and implementation | Construction, parameters and limitations | Demo condition and selected role |
|---|---|---|
| [ORG-PARENT](../org_parent/run.py) | Groups every path by its full repository-relative POSIX parent. Root files use `.`; equal directory basenames in different branches remain distinct. Deterministic, natural occupied K. Directory layout supplies organizational information. | One fixed reference per context. Its fresh partition supplies both occupied K and the full size vector in the example. |
| [LEIDEN-CALL](../leiden_call/run.py) | Full universe; positive directed non-self pairs become binary A. An undirected edge in A + Aᵀ has weight 1 or 2. Optimize weighted ModularityVertexPartition, singleton initial membership, iterations −1, max community size 0 and supplied seed. Append each isolate as a singleton. An observed edgeless graph returns all singletons; unavailable/incomplete or invalid calls prevent the request. No resolution sweep or prescribed K. | Natural K at seed 0 here. Selected runs use one seed per repetition and can donate occupied K/sizes at that repetition. Local-declared evidence excludes unresolved/dynamic targets. |
| [TFIDF-KM-ID](../tfidf_km_id/run.py) | Fixed native identifier occurrences and full sorted vocabulary. Split non-letter/mark separators, lower-to-upper and acronym boundaries, lowercase, drop one-character terms and fixed language keywords. Sparse float64, TF = 1 + ln(count), smoothed IDF = 1 + ln((1+N)/(1+df)), row L2. KMeans uses supplied K/seed, k-means++, 10 initializations, Lloyd, max_iter 300, tol 1e−4. Retains zero/duplicate rows; occupied K can fall short. No features anywhere or any unavailable row blocks the fit. Partial known rows carry warnings. | Demo K is ORG's occupied K. Selected K is supplied by an eligible recipe. Text, seed and K drive membership; directory labels and call edges are absent from the fit. |
| [RAND-BAL-K](../random_controls/run.py) | Given N, K and seed, divide N by K; first N mod K capacities get one extra. Permute canonical entity indices with NumPy Generator(PCG64(seed)); take consecutive capacity slices. All K groups occupied. | Demo K from ORG. A K-matched control for variation under balanced capacities, including same-repeat donors where scheduled. |
| [RAND-SIZE](../random_controls/run.py) | Requires a complete positive occupied capacity vector summing to N. Direct route obtains descending capacities through `common.partition.conditioning`. Same seeded allocator; reproduces donor sizes with new assignments, then canonicalizes labels. Distinct donor partitions may have identical sizes. | Uses the fresh validated ORG receipt here. Selected recipe uses eligible same-axis full-source parent sizes, including TF-IDF's actual sizes. Identical size-only scores follow by construction. |

**Demonstrated five-family command** (construction and Evaluation) and independent native readback for each family:

```powershell
& $Py -I -B "$Checkout/scripts/run_example.py" --prepared $Prepared --output $Results
& $Py -I -B "$Checkout/scripts/report_example.py" --results "$Results/results.json" --output "$Work/verified.csv"
```

Use a new results directory for a fresh run. For individual direct requests, `run.py` is an ordinary source entry point. The following PowerShell block runs the same families sequentially, deriving K through the saved ORG run. The combined example above additionally authenticates the donor, scores each native candidate and records the conditioning receipt.

```powershell
$Direct = Join-Path $Work 'direct runs'
$InputFile = Join-Path $Prepared 'input.json'
$Org = & $Py -E -s -B "$Checkout/run.py" run --input $InputFile --output $Direct --treatments ORG-PARENT | ConvertFrom-Json
$Donor = Join-Path $Org.path 'partition.json'
& $Py -E -s -B "$Checkout/run.py" run --input $InputFile --output $Direct --treatments LEIDEN-CALL TFIDF-KM-ID RAND-BAL-K --k $Org.k_actual --seeds 0
& $Py -E -s -B "$Checkout/run.py" run --input $InputFile --output $Direct --treatments RAND-SIZE --conditioning $Donor --seeds 0
```

## Selected five-repeat protocol

The selected plan has one fixed ORG run per context and stochastic repetition r = 0..4 with effective seed r. Within each r, natural Leiden and eligible parent recipes donate K to TF-IDF and RAND-BAL-K, and positive occupied sizes to RAND-SIZE. TF-IDF children can donate their achieved sizes. PetClinicC0 also has an explicit fixed-K2 arm. Core main views include MSExtractor, HierDec, RLDec and MonoEmbed; PetClinic adds Mo2oM-Hard, Data-Centric and MAGNET-Source. Additional native Java contexts run the eligible Baseline families without main parents. Equal physical specifications can share a job within a context and repetition. Logical recipe links, parent identities and held slots remain separate. A single ORG job may appear as a descriptive fixed reference at several repetitions.

Parent intake authenticates capture files and exact aliases, rejects duplicate, unknown or missing source membership and checks reported occupied groups where supplied. Overlap or partial native results need an explicitly eligible hard full-source view. A rejected or missing parent holds its dependents. A comparison requiring matched K also checks achieved occupancy. Pair metrics within the same repetition and scope; compare like inputs, snapshots, evidence and evaluator. The example's ORG-conditioned controls demonstrate baseline-to-baseline conditioning. They do not establish a main-method comparison. [Slot generation](../evaluation/final5_run.py) · [Parent readers](../evaluation/final5_parents.py) · [Comparison and summary code](../evaluation/final5_report.py)


## Four-language inputs and repeated execution

For the direct adapters, provide a JSON locator with a `schema_version` of `baseline-selected-subjects-v1` and a `subjects` array. Each row contains `language`, `project`, `repository`, `revision`, `cohort`, `producer`, `package_root`, `native_path`, `expected_bytes` and `expected_sha256`. Use exact values from your selected delivery. JavaScript also requires `frozen_inventory`. Java checks the execution manifest and canonical member of the package manifest. Go compares completion and repository/extractor revisions. JavaScript verifies its package index, frozen commit and implementation bindings. Direct Python intake selects the 0.4.7 producer, while the captured-file quickstart selects 0.4.10. See [metadata checks](../adapter/build.py) and [operation readback](../evaluation/prepare.py).

From the checkout, use `run.py --config FILE adapt --language LANGUAGE --project PROJECT --subjects LOCATOR --output NEW_DIRECTORY`. Use absolute locator paths for independent execution. To produce the five-family prepared pair directly from this locator, run `python -B -m evaluation.prepare_native --subjects LOCATOR --language LANGUAGE --project PROJECT --config FILE --output NEW_DIRECTORY`. Then use the same run and report commands as Parcel. For embedded Java static semantics, use `python -B -m evaluation.legacy5_native --archive ZIP --selection JSON --config FILE --output NEW_DIRECTORY`. This route expects a digest-bound native archive, its HANDOFF_INDEX and relocation map, the selected primary run, base schema, static extension schema and execution manifest. Each subject produces its own prepared input/evidence pair. The [portable Java fixture](../evaluation/tests/native_java_fixture.py) constructs a complete example of that transport.

For a five-repeat series, use the command below from the checkout. Its native ORG and within-repetition Leiden outputs supply eligible parents. The run writes a plan, job and request indices, all seven positions, summaries and paired differences after receipt verification. Each occupied output is protected. The library also exposes `main_parent` for explicitly supplied authenticated native main-method captures and `Runner.context` for those eligible comparison arms.

```powershell
& $Py -E -s -B -m evaluation.final5_run --prepared $Prepared --output "$Work/parcel repetitions" --campaign parcel-five-repeat
```
