# Layout and installation

Each method has a launcher and dependency declarations. Mo2oM and DCP bind to an operator-supplied implementation for execution. The Windows local reference stack uses CPython 3.11 x64. Mo2oM requires a JDK supporting source-file launch. DCP uses both javac and java. Temurin 21 was used for verification. Run the commands in the [quickstart](../README.md) to establish `$M`, `$T` and `$EnvRoot`.

| Location | Contents |
| --- | --- |
| `msextractor/msextractor`, `hierdec/hydec`, `rldec/rldec` | Importable method packages, native loaders, defaults and serialization classes |
| `mo2om/scripts` and `mo2om/config` | Governed-source launcher, file pins and model configuration. The operator supplies the adapted runtime including the Java scanner, JARs and Python helpers. |
| `magnet/graph_embedding` | Identifier tokenizer, Word2Vec, DMoN and native selector |
| `data-centric/scripts` and `data-centric/config` | DCP launcher, pinned external implementation, model, corpus and frontend dependency declarations. |
| `monoembed/hosted` | Pinned hosted environment, model composition, archive and numerical contracts |
| `examples`, `profiles`, `scripts` | Adapter producer recipe and starter, selected scientific settings, sealed package reader and focused checks |

### Set up a local method

Set `$Method` to the directory name in its profile. Use a fresh environment. The Mo2oM and DCP launchers accept an absolute `--implementation-root` for execution. Their saved-output checks use the sealed inputs and result directory. Ray child processes can use an explicit candidate package directory as shown in the RLDec profile. A package installation of the project itself is optional. MSI/CPU wheel requirements depend on platform. The locks capture the Windows environment used by each route. DCP's host freeze includes ancillary system packages. Its separate container declaration covers the Linux numerical stack.

```powershell
py -3.11 -m venv "$EnvRoot/$Method"
$Python = "$EnvRoot/$Method/Scripts/python.exe"
if ($Method -in 'mo2om', 'rldec', 'data-centric') {
    $Torch = if ($Method -eq 'rldec') { '2.2.2+cpu' } else { '2.9.1+cpu' }
    & $Python -m pip install "torch==$Torch" --index-url https://download.pytorch.org/whl/cpu
    if ($LASTEXITCODE -ne 0) { throw 'CPU Torch installation failed' }
}
& $Python -m pip install -r "$M/$Method/requirements-windows.txt"
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
& $Python -m pip check
```

### Containers

The six local methods retain their applicable Python and JDK bases, Linux dependencies and worker entrypoints. Build from the Methods component as context. Each Dockerfile has its own allowlist. The included inventory authenticates candidate implementation bytes. The ordinary launcher performs the native checks. The Linux engine was unavailable during candidate verification. The build contexts, file hashes, entrypoints and documented mount layout were checked statically.

```powershell
$Method = 'hierdec'
docker build --file "$M/$Method/docker/Dockerfile" --tag "m2m-$Method" "$M"
$P = "$M/examples/adapter-publications/java/hierdec/ticket-monster/package"
$RunParent = New-Item -Force -ItemType Directory "$T/container results"
docker run --rm --mount "type=bind,source=$P,target=/input,readonly" --mount "type=bind,source=$($RunParent.FullName),target=/opt/methods/runs" "m2m-$Method" run --package /input --out "/opt/methods/runs/Ticket starter"
```

Use the same arguments as the local method profile with in-container paths. For Mo2oM add both `--mount "type=bind,source=$Impl,target=/implementation,readonly"` and `--mount "type=bind,source=$Model,target=/model,readonly"` before the image name. Add `--implementation-root /implementation --model /model` to the run arguments. For MAGNET mount NLTK data at `/nltk` read-only and use `--nltk-data /nltk`. For DCP add `--mount "type=bind,source=$Impl,target=/implementation,readonly"` and `--mount "type=bind,source=$Resources,target=/resources,readonly"` before the image name. Add `--implementation-root /implementation --resources /resources` to the run arguments. Set `$Impl` separately for each worker. The project-owned wrappers and dependency locks are installed at build time. Only the runtime invocation reads the external implementation. The local-method images do not contain model weights. Docker's shared memory allocation must accommodate RLDec's 512 MiB Ray object store and working headroom, for example `--shm-size=1g`. MonoEmbed's supported numerical route uses Colab L4.
