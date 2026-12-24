# -*- coding: utf-8 -*-
"""B-06: OCR token is explicit and has no home-directory file fallback."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ocr_service"))

from token_config import OCRTokenMissing, load_ocr_token  # noqa: E402


def test_process_env_is_the_authoritative_source(monkeypatch):
    monkeypatch.setenv("OCR_API_TOKEN", "  token-from-process-env  ")
    assert load_ocr_token() == "token-from-process-env"
    assert load_ocr_token(allow_windows_user_env=True) == "token-from-process-env"


def test_missing_token_is_explicit_and_never_reads_home_file(monkeypatch, tmp_path):
    monkeypatch.delenv("OCR_API_TOKEN", raising=False)
    (tmp_path / ".aitutors").mkdir()
    (tmp_path / ".aitutors" / "ocr_token").write_text("legacy-file-token", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert load_ocr_token(require=False) is None
    with pytest.raises(OCRTokenMissing):
        load_ocr_token(require=True)


def test_windows_user_env_is_only_consulted_when_explicit(monkeypatch):
    monkeypatch.delenv("OCR_API_TOKEN", raising=False)
    called = {"count": 0}

    def _win():
        called["count"] += 1
        return "windows-user-token"

    import token_config

    monkeypatch.setattr(token_config, "_windows_user_token", _win)
    assert load_ocr_token(require=False) is None
    assert called["count"] == 0
    assert load_ocr_token(allow_windows_user_env=True, require=True) == "windows-user-token"
    assert called["count"] == 1


def test_batch_convert_pdf_has_no_legacy_file_fallback(monkeypatch):
    monkeypatch.setenv("OCR_API_TOKEN", "phase-b-test-token")
    sys.path.insert(0, str(ROOT / "ocr_service"))
    import batch_convert_pdf as b

    monkeypatch.delenv("OCR_API_TOKEN", raising=False)
    assert b._load_token() is None


def test_formal_ocr_files_do_not_reference_legacy_token_file():
    for path in (
        ROOT / "ocr_service" / "batch_convert_pdf.py",
        ROOT / "scripts" / "pac_ocr_runner.py",
        ROOT / "ocr_service" / "token_config.py",
    ):
        text = path.read_text(encoding="utf-8")
        assert "~/.aitutors/ocr_token" not in text
        assert '.aitutors", "ocr_token' not in text
