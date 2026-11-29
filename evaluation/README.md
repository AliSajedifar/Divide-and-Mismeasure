# Mono2Micro saved-output evaluation

Score a saved decomposition against evidence from the same source snapshot. The command-line entry point is `python -m mono2micro_eval`. The default ordinary request produces ten scalar rows, including four fixed-reference agreement results.

The evaluator implementation and authored examples use Apache-2.0. The notices identify the common tokenizer expression, scientific references and source-derived observations. [License](LICENSE) · [Attribution](NOTICE.md)

## Windows PowerShell quickstart

Start in the directory containing `pyproject.toml`. Use the same PowerShell session throughout. The examples need CPython 3.11 and no application runtime dependencies. The build uses setuptools and pip. Each output path must be fresh.

```powershell
$evaluation = (Get-Location).Path
$work = Join-Path $env:TEMP ("Mono2Micro quickstart " + [guid]::NewGuid())
$source = New-Item -ItemType Directory -Path (Join-Path $work 'package') -Force
Copy-Item pyproject.toml,mono2micro_eval,LICENSE,NOTICE.md,licenses -Destination $source -Recurse
py -3.11 -m venv "$work/env"
$python = "$work/env/Scripts/python.exe"
& $python -I -B -m pip wheel --disable-pip-version-check --no-deps --wheel-dir "$work/dist" "$source"
$wheel = (Get-ChildItem "$work/dist/mono2micro_eval-*.whl" -File).FullName
& $python -I -B -m pip install --disable-pip-version-check --no-deps "$wheel"
& $python -I -B -m mono2micro_eval --help
```

Orchard uses an MSExtractor class partition and an explicit synthetic reference. Dispatch uses a MonoEmbed result and a preserved native axis. Its request, native result, evidence and axis can be copied together.

```powershell
Copy-Item examples/dispatch "$work/dispatch input" -Recurse
Push-Location $work
& $python -I -B -m mono2micro_eval evaluate --manifest "$evaluation/manifests/ordinary-example-static-v1_3.json" --out orchard
& $python -I -B -m mono2micro_eval evaluate --manifest "./dispatch input/request.json" --out dispatch
& $python -I -B "$evaluation/scripts/verify_packet.py" orchard
Copy-Item dispatch "dispatch packet copy" -Recurse
& $python -I -B "$evaluation/scripts/verify_packet.py" "dispatch packet copy"
& $python -I -B -m mono2micro_eval report --results "dispatch packet copy" --out dispatch-review.html
Get-Content dispatch/results.jsonl | ConvertFrom-Json | Format-Table family,component,value,status,reason_code
Get-Item dispatch-review.html | Select-Object -ExpandProperty FullName
Pop-Location
```

Orchard has ten numeric results. Dispatch has six, including SM = −0.375, CHD = 2/3 and CHM = 3/4. Its four reference rows are `UNAVAILABLE / REFERENCE_POLICY_NOT_AVAILABLE`. The HTML can be regenerated using only the completed packet’s `manifest.json` and `results.jsonl`. The verifier checks their internal consistency and prints observed digests. Authentication of external evidence requires the original bytes and a trusted identity.

## Using other inputs

Use the [manifest substitution example and reader contracts](docs/usage.md) to prepare a request. The [metric specifications](docs/metrics.md) explain the ordinary, dual-view, native-cover and normalized seven-metric contracts. The [developer guide](docs/development.md) covers extension, installation resources and independent tests. [Attribution and license notices](NOTICE.md)
