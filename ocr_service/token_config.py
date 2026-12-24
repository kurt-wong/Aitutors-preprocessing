# -*- coding: utf-8 -*-
"""Canonical OCR token loading (B-06).

The only implicit source is the process ``OCR_API_TOKEN`` environment variable.
On Windows, the long-running PDF-only runners may explicitly resolve the
current user's environment variable through PowerShell (OD-10); that is an
opt-in source, not an automatic file fallback.  No repository file, archive
config, or home-directory token file is read.
"""
from __future__ import annotations

import os
import subprocess


class OCRTokenMissing(RuntimeError):
    """Raised when no authorized OCR token is configured."""


def _windows_user_token() -> str | None:
    if os.name != "nt":
        return None
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Environment]::GetEnvironmentVariable('OCR_API_TOKEN','User')",
            ],
            text=True,
        ).strip()
    except Exception:
        return None
    return out or None


def load_ocr_token(
    *,
    allow_windows_user_env: bool = False,
    require: bool = True,
) -> str | None:
    """Return the OCR token using an explicit, auditable precedence order.

    Precedence:
      1. process env ``OCR_API_TOKEN``;
      2. current Windows user env, only when the caller opts in;
      3. missing/error (raise when ``require`` is true, otherwise ``None``).

    A file in the user's home directory is never consulted.
    """
    value = os.environ.get("OCR_API_TOKEN", "").strip()
    if value:
        return value
    if allow_windows_user_env:
        value = _windows_user_token()
        if value:
            return value
    if require:
        raise OCRTokenMissing(
            "OCR_API_TOKEN is not configured; set the process environment "
            "variable explicitly (no file fallback is allowed)"
        )
    return None
