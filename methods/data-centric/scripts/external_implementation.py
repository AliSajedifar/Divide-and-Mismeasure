"""Check an operator-supplied DCP worker and load its pinned Python modules."""
import argparse
import hashlib
import importlib.abc
import importlib.machinery
import json
from pathlib import Path


BINDING = Path(__file__).resolve().parents[1] / "config/external-implementation.json"


def verified_files(root):
    if root is None or not root.is_absolute() or not root.is_dir():
        raise ValueError("Supply --implementation-root with an absolute directory containing the authorized DCP worker")
    root = root.resolve()
    files = {}
    for record in json.loads(BINDING.read_bytes())["files"]:
        name = record["path"]
        if name == "sourceCodeParser/pom.xml":
            continue  # Maven descriptor is provenance only. This runner invokes javac directly.
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError(f"Missing external DCP file or path outside implementation root: {name}")
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError(f"External DCP file differs from the qualified worker: {name}")
        files[name] = path
    return files


class NativeModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Expose only the verified worker modules, without adding its directory to sys.path."""

    def __init__(self, files):
        self.modules = {name[:-3].replace("/", "."): path for name, path in files.items() if name.endswith(".py")}

    def find_spec(self, fullname, path, target=None):
        if fullname == "Bert":
            return importlib.machinery.ModuleSpec(fullname, self, is_package=True)
        if fullname in self.modules:
            spec = importlib.machinery.ModuleSpec(fullname, self, origin=str(self.modules[fullname]))
            spec.has_location = True
            return spec
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        path = self.modules.get(module.__name__)
        if path is not None:
            exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--implementation-root", required=True, type=Path)
    try:
        files = verified_files(parser.parse_args().implementation_root)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(f"{len(files)} external DCP runtime files verified")
