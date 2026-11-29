# Data-Centric Process (DCP)

DCP first clusters ORM table documents with averaged MiniLM L6/L12 embeddings, TF-IDF, normalization and Ward linkage. It stages byte-preserving governed Java source in the original production layout, compiles its frontend and transfers table evidence to native source records.

The worker is external. Only existing authorized holders can currently supply the benchmark-adapted implementation derived from revision `f603fe0d2615c47f344c1abe35b3b0d39653cd24`. A pristine checkout has different bytes. The [implementation manifest](../../data-centric/config/external-implementation.json) identifies the 23 required runtime files and the Maven descriptor retained for provenance.

Set `$Method = 'data-centric'` and install the method environment. Use the Adapter recipe for `personal-finance` and keep its result in `$P`. The output directory must be fresh. [Installation](../METHODS_LAYOUT.md) · [Adapter recipe](../../examples/README.md)

```powershell
$Impl = (Resolve-Path -LiteralPath (Read-Host 'Authorized DCP adapted implementation directory')).Path
$Python = "$EnvRoot/data-centric/Scripts/python.exe"
$Resources = "$M/data-centric/resources"
& $Python -I -B "$M/data-centric/scripts/external_implementation.py" --implementation-root "$Impl"
if ($LASTEXITCODE -ne 0) { throw 'DCP implementation binding failed' }
& $Python -B "$M/data-centric/scripts/setup_resources.py" --dest "$Resources"
if ($LASTEXITCODE -ne 0) { throw 'DCP resource setup failed' }
& $Python -B "$M/data-centric/scripts/run_java.py" run --package "$P" --out "$T/Table example" --table-k 3 --resources "$Resources" --implementation-root "$Impl"
if ($LASTEXITCODE -ne 0) { throw 'Method execution failed. Inspect the native diagnostics.' }
& $Python -B "$M/data-centric/scripts/run_java.py" check --package "$P" --out "$T/Table example"
```

Supply the pinned adapted DCP directory, including the extracted serializer, BERT module and Java frontend sources. The launcher validates these files before execution. Saved-output `check` uses the sealed package and saved result. Use a JDK with javac and java. Acquisition verifies the two pinned sentence-transformer snapshots, NLTK stopwords/WordNet archives and six Maven JARs. The selected dependency classes match those in the original shaded frontend. The launcher compiles the verified external Java sources into the new run and puts those classes first on the JVM classpath. The clusters and serialization use `Data/<subject>/…` relative paths in that private working directory. [External implementation files and hashes](../../data-centric/config/external-implementation.json) · [Model and corpus hashes](../../data-centric/config/resource-binding.json) · [Java dependency URLs and hashes](../../data-centric/config/java-dependencies.json)

The Personal Finance example uses table K=3. The native source selector uses KMeans random_state 77, n_init 30 and max_iter 300, then eleven seeded Louvain resolutions from 1.0 down by 0.1. Table-cluster count and the elbow bound eligibility. The last eligible tie at or above zero wins. A missing elbow can fail. An empty native selection exits 2. Read `AllClasses.txt`, `ClassTable.txt`, `methodCalls.txt`, `PotentialService*`, `microservices.txt` and `java-trace.txt` together. The verified example produced six source groups covering 79/79 records. Readback compares the recorded Java extraction order and normalized row multiplicities. A layer with no declarations has no intermediate file. A read or write failure in a populated layer stops extraction.

Final175 used the separately adapted Java source tail. The Final1050 JavaScript V28 and Go V29 policies reselected saved candidates. V28 allowed 3–4 groups. Go V29 allowed 2–4 final groups while retaining a 3–4 graph bound and table K=3. These were language- and cohort-specific rules.

[Selected scientific settings](../../profiles/selected-settings.json) · [Source attribution](../../NOTICES.md)
