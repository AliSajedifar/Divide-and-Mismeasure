# Mono2Micro Adapter

Prepare loss-aware decomposition inputs from authenticated parser records. Each treatment specifies its entity unit, order, mappings, losses and verification rules. Start with the Go file-document example below. Use the [compatibility matrix](docs/DATA_CONTRACTS.md) to select other readers and the [extension guide](docs/ARCHITECTURE.md) to add a treatment.

The project licenses its Adapter code and documentation under Apache-2.0. The fixed corpus and test extracts have separate dispositions. [License](LICENSE) · [Notices](docs/NOTICES.md)

## Install and run the Go example

Use Windows x64, PowerShell 7.4+, CPython 3.11 and JDK 21 (`java` and `javac` on PATH). Start PowerShell **in the Adapter directory**. Prepare a writable checkout or source export of the external parser at commit `a533ff4ada36842372e0e6e9e56c11368e44b3ef`. Enter its `go` subdirectory and the directory with Jackson core/databind 2.22.0 and annotations 2.22 when prompted. Git is needed if obtaining source by cloning. Follow the [pinned parser build instructions](https://github.com/AliSajedifar/loss-aware-parsers/blob/a533ff4ada36842372e0e6e9e56c11368e44b3ef/go/README.md).

Keep the blocks in one session. Choose an absent absolute work directory outside both source trees. Staging the distribution keeps setuptools build files outside the checkout.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$Adapter = (Get-Location).Path
$Parser = (Resolve-Path -LiteralPath (Read-Host 'Pinned parser go directory')).Path
$env:GOPARSER_JAVA_DEPS = (Resolve-Path -LiteralPath (Read-Host 'Jackson jar directory')).Path
$Work = [IO.Path]::GetFullPath((Read-Host 'New absolute work directory'))
if (Test-Path -LiteralPath $Work) { throw 'Choose a fresh work directory' }
$Stage = New-Item -ItemType Directory -Path "$Work/build source"
Copy-Item -LiteralPath (Get-ChildItem -LiteralPath $Adapter | Where-Object Name -in @('src','configs','schemas','scripts','tools','docs','examples','tests','pyproject.toml','README.md','MANIFEST.in','LICENSE','requirements.lock','requirements-runtime.lock')).FullName -Destination $Stage -Recurse
Set-Location -LiteralPath $Work
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
py -3.11 -m venv env
$Python = Join-Path $Work 'env/Scripts/python.exe'
$Cli = Join-Path $Work 'env/Scripts/m2m-adapters.exe'
& $Python -I -m pip wheel --no-deps --wheel-dir wheels $Stage.FullName
$Wheel = (Get-Item wheels/m2m_adapters-1.2.0.dev1-py3-none-any.whl).FullName
& $Python -I -m pip install --require-hashes -r "$Adapter/requirements-runtime.lock"
& $Python -I -m pip install --no-deps $Wheel
& $Python -I -m pip check
& $Python -I -B -c "import sys,m2m_adapters.cli as c; from m2m_adapters.registry import registry_path,method_registry; print(sys.executable,c.__file__,registry_path(),list(method_registry()),sep='\n')"
```

Build the native validator. The build report binds its class files, compiler/source and Jackson jars at their actual paths. Leave them in place for readback.

```powershell
& $Python -B "$Parser/scripts/verified_java.py" build | Set-Content -LiteralPath 'validator-build.json' -Encoding utf8NoBOM
$Native = Join-Path $Adapter 'tests/fixtures/go-native-rich'
$Config = Join-Path $Adapter 'examples/go-monoembed.json'
$Result = (& $Cli adapt --input-mode go-native-v1 --method monoembed --subject fixture --input-root $Native --output-root 'fixture run' --config-json $Config | Select-Object -Last 1) | ConvertFrom-Json
& $Cli inspect-go --input-root $Native --run-root $Result.run_root --config-json $Config --source-path 'tiny/cases.go'
```

The hand-augmented native fixture yields `EMITTED_EXPLICIT_ADAPTED_INPUT`, 16 sealed members and 16 ordered source documents. Ordinal 11 has path `tiny/cases.go`, an ID beginning `go-file:a874c663` and the source declaration `func Cases()`. A valid PARTIAL context instead publishes a diagnostic terminal with zero documents. Read the terminal before using the output. Hosted encoding, clustering and returned assignments require a separate method run.

See [own-project input, configuration and readback](docs/go-native-v1.md), [portable tests](docs/TEST_STRATEGY.md), [source launcher](scripts/adapter_source.py) and [license and attribution](docs/NOTICES.md).



## English lexical projections

For Java MSExtractor, HierDec and RLDec matrix generation and verification, JavaScript and Python projection/verification pipelines, and the four-language PetClinic C0 route, set the absolute path of your legitimately obtained copy of the 179-token, Adapter-formatted resource before starting the process.

```powershell
$env:M2M_ADAPTER_STOPWORDS_FILE = (Resolve-Path -LiteralPath (Read-Host 'Path to your Adapter-formatted English stopword file')).Path
```

The reader authenticates the exact bytes against SHA-256 `3aff0320ac7e3f29079f62a289e82948b843791ccec51471460909c61d8a299a`. The setting also applies to source tests exercising these routes. The Adapter uses no fallback list or download. Plain NLTK archive members have different formatting. A different corpus would change the lexical mask and can change vocabulary, TF-IDF, similarities and downstream results. The Go no-stopword route described above and the already projected Ticket Monster starter run without this setting.
