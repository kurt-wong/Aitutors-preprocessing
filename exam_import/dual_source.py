# -*- coding: utf-8 -*-
"""Question-level cross-check for DOCX/PDF source pairs.

File-level pairing (``pairing.py``) is deliberately reported separately.  This
module only compares the parsed question content of two *already extracted*
sources and preserves every conflict; it never picks one source as authoritative
and never promotes file pairing to Question-level agreement.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import extract
import segment


def _norm(text: str) -> str:
    return re.sub(r"[\s\u3000]+", "", text or "").lower()


def _unit_map(parsed: dict[str, Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for u in parsed.get("units") or []:
        nums = [int(n) for n in u.get("question_numbers") or []]
        for n in nums:
            out[n] = u
    return out


def _stem(u: dict[str, Any]) -> str:
    return u.get("stem_text") or ""


def _options(u: dict[str, Any]) -> list[tuple[str, str]]:
    return [(str(o.get("label") or ""), str(o.get("text") or ""))
            for o in (u.get("options") or [])]


def _answers(u: dict[str, Any]) -> list[str]:
    if u.get("unit_type") == "composite_question":
        return [str(a.get("value_text") or "") for a in (u.get("answers") or [])]
    return [str(u.get("answer") or "")]


def compare_sources(
    path_a: str | Path,
    path_b: str | Path,
    *,
    subject: str = "",
    ocr_text_a: str | None = None,
    ocr_text_b: str | None = None,
) -> dict[str, Any]:
    """Compare question content of two source files.

    Returns a report with explicit ``file_level_pairing`` and
    ``question_level`` sections.  A Question-level match is only reported when
    both sides actually have the same parsed question numbers and normalized
    stem/options/answer content.
    """
    a, b = Path(path_a), Path(path_b)
    da = extract.load(a, ocr_text=ocr_text_a)
    db = extract.load(b, ocr_text=ocr_text_b)
    pa = segment.segment(da["lines"], subject)
    pb = segment.segment(db["lines"], subject)
    ua, ub = _unit_map(pa), _unit_map(pb)
    numbers = sorted(set(ua) | set(ub))
    mismatches = []
    compared = 0
    for n in numbers:
        x, y = ua.get(n), ub.get(n)
        if x is None or y is None:
            mismatches.append({"question_number": n,
                               "status": "MISSING_IN_ONE_SOURCE",
                               "only_in": "A" if x is not None else "B"})
            continue
        compared += 1
        stem_match = _norm(_stem(x)) == _norm(_stem(y))
        opts_match = [(l, _norm(t)) for l, t in _options(x)] == [
            (l, _norm(t)) for l, t in _options(y)
        ]
        ans_match = [_norm(v) for v in _answers(x)] == [_norm(v) for v in _answers(y)]
        if stem_match and opts_match and ans_match:
            status = "QUESTION_LEVEL_MATCH"
        else:
            status = "QUESTION_LEVEL_CONFLICT"
        if status != "QUESTION_LEVEL_MATCH":
            mismatches.append({
                "question_number": n,
                "status": status,
                "stem_match": stem_match,
                "options_match": opts_match,
                "answer_match": ans_match,
                "source_a_stem": _stem(x)[:300],
                "source_b_stem": _stem(y)[:300],
            })
    return {
        "source_a": str(a),
        "source_b": str(b),
        "formats": [da.get("source_format", a.suffix.lstrip(".")),
                    db.get("source_format", b.suffix.lstrip("."))],
        "file_level_pairing": {
            "source_a": str(a),
            "source_b": str(b),
            "same_file_pair_rule": "filename/directory only (pairing.py); not Question identity",
            "note": "File-level pairing is not evidence of Question-level consistency",
        },
        "question_level": {
            "compared": compared,
            "matched": compared - len([m for m in mismatches if m["status"] == "QUESTION_LEVEL_CONFLICT"]),
            "conflicts": [m for m in mismatches if m["status"] == "QUESTION_LEVEL_CONFLICT"],
            "missing": [m for m in mismatches if m["status"] == "MISSING_IN_ONE_SOURCE"],
            "structured": True,
            "no_source_overwrite": True,
            "conflict_note": "Both original evidence sides are retained; conflicts are not auto-resolved",
        },
    }
