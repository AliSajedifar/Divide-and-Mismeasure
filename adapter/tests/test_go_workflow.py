"""Operational contracts for current Go runs and a real, caller-selected validator."""

import json
import os
import shutil
from pathlib import Path

import pytest

from m2m_adapters.cli import main
from m2m_adapters.go_adapter import governance
from m2m_adapters.go_adapter.contracts import InputError
from m2m_adapters.go_adapter.inspect import inspect_package
from m2m_adapters.go_adapter.intake import configured_validator
from m2m_adapters.go_adapter.publication import environment_record

FIXTURE = Path(__file__).parent / "fixtures/go-native-rich"


def test_logical_resources_and_runtime_locks():
    assert governance.implementation_file("src/m2m_adapters/go_adapter/governance.py") == Path(governance.__file__)
    assert set(governance.registry()["methods"]) == {
        "rldec",
        "mo2om",
        "msextractor",
        "hierdec",
        "magnet",
        "data-centric",
        "monoembed",
    }
    assert environment_record()["locks_unchanged"].keys() == {"requirements.lock", "requirements-runtime.lock"}


def test_caller_relative_invalid_config(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path("relative config.json").write_text("[]", encoding="utf-8")
    args = [
        "adapt",
        "--method",
        "monoembed",
        "--subject",
        "fixture",
        "--input-root",
        "unused input",
        "--output-root",
        "unused output",
        "--config-json",
        "relative config.json",
    ]
    assert main(args) == 2
    out, err = capsys.readouterr()
    assert not out and "Adapter configuration must be a JSON object" in err
    assert not Path("unused output").exists()


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({}, "required"),
        ({"native_validator_identity": "old", "java_executable": "different"}, "already selects Java"),
        ({"native_validator_build": "new", "native_validator_identity": "old"}, "exactly one"),
        ({"database_mode": "supplement"}, "NOT_IMPLEMENTED"),
        ({"scope": "all"}, "unknown native configuration"),
    ],
)
def test_configuration_rejections(config, message):
    with pytest.raises(InputError, match=message):
        configured_validator(config)


def test_current_build_readback(tmp_path, monkeypatch, capsys):
    """Set M2M_GO_VALIDATOR_BUILD to genuine verified_java.py build output."""
    report = os.environ["M2M_GO_VALIDATOR_BUILD"]
    source = FIXTURE.resolve()
    report_path = Path(report).resolve(strict=True)
    java = shutil.which("java")
    assert java is not None
    monkeypatch.chdir(tmp_path)
    shutil.copyfile(report_path, "actual build.json")
    config = {"native_validator_build": "actual build.json", "java_executable": java}
    Path("config file.json").write_text(json.dumps(config), encoding="utf-8")
    assert Path(configured_validator(config)["java"]) == Path(java).resolve()
    with pytest.raises(InputError, match="select a Java 21 executable"):
        configured_validator({**config, "java_executable": "absent runtime.exe"})
    shutil.copytree(source, "native input")
    args = [
        "adapt",
        "--input-mode",
        "go-native-v1",
        "--method",
        "monoembed",
        "--subject",
        "fixture",
        "--config-json",
        "config file.json",
        "--input-root",
        "native input",
        "--output-root",
        "my output",
    ]
    assert main(args) == 0
    package = Path(json.loads(capsys.readouterr().out.splitlines()[-1])["run_root"])
    summary = inspect_package(package, Path("native input"), config, "tiny/cases.go")
    assert (summary["members"], summary["documents"], summary["source"]["ordinal"]) == (16, 16, 11)
    assert summary["source"]["content_sha256"] == "47647b33f24503fe2f1b6fe027e13ae91677e52236c47bdaa14314ef7cc7800d"
    assert "func Cases() {" in summary["source"]["preview"]
    assert main(args) == 2  # An occupied subject is never overwritten.
    damaged = tmp_path / "damaged copy"
    shutil.copytree(package, damaged)
    with (damaged / "unit-documents.jsonl").open("ab") as stream:
        stream.write(b" ")
    assert (
        main(
            [
                "inspect-go",
                "--run-root",
                str(damaged),
                "--input-root",
                "native input",
                "--config-json",
                "config file.json",
            ]
        )
        == 2
    )
    assert "checksum/membership mismatch" in capsys.readouterr().err
