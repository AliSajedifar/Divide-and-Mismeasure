"""Resolve resources from the same source tree or installation as this package."""
import sysconfig
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
SOURCE_ROOT = PACKAGE.parents[1]
SOURCE_LAYOUT = PACKAGE.parent.name == "src" and (SOURCE_ROOT / "pyproject.toml").is_file()
DATA = SOURCE_ROOT if SOURCE_LAYOUT else Path(sysconfig.get_path("data"))


def logical_name(path: Path) -> str:
    if path.is_relative_to(PACKAGE):
        return "src/m2m_adapters/" + path.relative_to(PACKAGE).as_posix()
    return path.relative_to(DATA).as_posix()


def implementation_file(name: str) -> Path:
    prefix = "src/m2m_adapters/"
    return PACKAGE / name.removeprefix(prefix) if name.startswith(prefix) else DATA / name
