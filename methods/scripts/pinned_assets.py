"""Acquire only manifest members and verify their original size and SHA-256."""
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
import shutil


def validate(path, spec):
    if not path.is_file() or path.stat().st_size != spec["bytes"]:
        raise ValueError(f"Missing or wrong file size: {path}")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != spec["sha256"]:
            raise ValueError(f"SHA-256 mismatch: {path}")


def acquire(destination, spec, url):
    path = Path(destination)
    if path.exists():
        validate(path, spec)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        with urlopen(url, timeout=120) as response, temp.open("wb") as stream:
            shutil.copyfileobj(response, stream)
        validate(temp, spec)
        # Concurrent writers have authenticated the same bytes.
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    print(path)


def corpus_url(filename):
    revision = "550b6625bcef1f2abff2ff770a5a0d272c9c6b2a"
    return f"https://raw.githubusercontent.com/nltk/nltk_data/{revision}/packages/corpora/{filename}"
