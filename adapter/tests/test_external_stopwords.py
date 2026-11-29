from pathlib import Path

import pytest

from m2m_adapters.core import text
from m2m_adapters.core.semantic_verification import _stopwords
from m2m_adapters.core.stopwords import STOPWORDS_ENV, english_stopwords


def test_no_corpus_on_explicit_go_tokenization(monkeypatch):
    monkeypatch.delenv(STOPWORDS_ENV, raising=False)
    assert text.tokenize("the packageValue", excluded_tokens=()) == ("the", "package", "value")
    with pytest.raises(ValueError, match=STOPWORDS_ENV):
        text.tokenize("the packageValue")
    monkeypatch.setenv(STOPWORDS_ENV, "relative.txt")
    with pytest.raises(ValueError, match="absolute path"):
        english_stopwords()


def test_missing_and_changed_corpus_rejected_by_both_readers(tmp_path: Path, monkeypatch):
    asset = tmp_path / "supplied.txt"
    monkeypatch.setenv(STOPWORDS_ENV, str(asset))
    for reader in (english_stopwords, _stopwords):
        with pytest.raises(ValueError, match="could not read"):
            reader()
    asset.write_bytes(b"test fixture: different bytes")
    for reader in (english_stopwords, _stopwords):
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            reader()


def test_missing_resource_is_an_actionable_acquisition_error(tmp_path, monkeypatch):
    from test_independent_semantics import _run_raw

    monkeypatch.delenv(STOPWORDS_ENV, raising=False)
    with pytest.raises(ValueError, match=STOPWORDS_ENV):
        _run_raw(tmp_path, monkeypatch, method="msextractor")
    assert not list((tmp_path / "output" / "runs").rglob("run-manifest.json"))
