"""Verify the external, benchmark-adapted Mo2oM worker without importing it."""
import argparse
import hashlib
import json
from pathlib import Path
import stat

METHOD = Path(__file__).resolve().parents[1]
MANIFEST = METHOD / "config" / "implementation.json"


def verify_implementation(path):
    if not path.is_absolute():
        raise ValueError("--implementation-root must be an absolute directory")
    root = path.resolve(strict=True)
    if not root.is_dir() or root.is_relative_to(METHOD.parents[1]):
        raise ValueError("--implementation-root must be a directory outside the distributed checkout")
    files = json.loads(MANIFEST.read_bytes())["files"]
    directories = {p.as_posix() for name in files for p in Path(name).parents}
    # The worker's script directory is an import root. Check every entry,
    # including empty directories, links and any additional Python modules.
    pending = [root]
    while pending:
        for child in pending.pop().iterdir():
            name = child.relative_to(root).as_posix()
            info = child.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Unexpected link in Mo2oM implementation: {name}")
            if stat.S_ISDIR(info.st_mode) and name in directories:
                pending.append(child)
            elif name not in files or not stat.S_ISREG(info.st_mode):
                raise ValueError(f"Unexpected Mo2oM implementation member: {name}")
    for name, expected in files.items():
        file = root / name
        if not file.is_file():
            raise ValueError(f"Missing pinned Mo2oM implementation member: {name}")
        if file.stat().st_size != expected["bytes"]:
            raise ValueError(f"Changed Mo2oM implementation member: {name}")
        with file.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected["sha256"]:
                raise ValueError(f"Changed Mo2oM implementation member: {name}")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("implementation_root", type=Path, help="Absolute local path to the dedicated worker tree")
    args = parser.parse_args()
    try:
        root = verify_implementation(args.implementation_root)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    print(f"Verified benchmark-adapted Mo2oM implementation at {root}")


if __name__ == "__main__":
    main()

