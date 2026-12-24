# -*- coding: utf-8 -*-
"""B-05 runnable LLM semantic path with an injected deterministic LLM boundary."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "exam_import"))

import extract  # noqa: E402
import llm_understanding  # noqa: E402


def _lines():
    material = "材料：一段共享材料。" * 20
    return [
        extract.Line(no=1, text="一、选择题"),
        extract.Line(no=2, text="阅读以下材料，回答第1、2题。"),
        extract.Line(no=3, text=material),
        extract.Line(no=4, text="1. 第一题"),
        extract.Line(no=5, text="A. 甲 B. 乙 C. 丙 D. 丁"),
        extract.Line(no=6, text="2. 第二题"),
        extract.Line(no=7, text="A. 甲 B. 乙 C. 丙 D. 丁"),
        extract.Line(no=8, text="参考答案"),
        extract.Line(no=9, text="1. A"),
        extract.Line(no=10, text="2. B"),
    ]


def test_prompt_contains_evidence_and_standard_a_b_rules():
    prompt = llm_understanding.build_prompt(
        _lines(), subject="测试", source_name="sample.docx"
    )
    assert "[L0001] 一、选择题" in prompt
    assert "Standard A" in prompt and "Standard B" in prompt
    assert "Not sufficient" in prompt
    assert "SUBJECT: 测试" in prompt
    assert "SOURCE: sample.docx" in prompt


def test_llm_result_becomes_one_composite_manifest_unit():
    refs = {
        "material": ["L0003"],
        "s1": ["L0004", "L0005"],
        "s2": ["L0006", "L0007"],
    }
    reply = {
        "units": [{
            "unit_id": "U1",
            "unit_type": "composite_question",
            "question_numbers": [1, 2],
            "printed_number": "1",
            "original_question_type": "single_choice",
            "section": "一、选择题",
            "question_evidence_ids": ["L0004", "L0005", "L0006", "L0007"],
            "stem_evidence_ids": ["L0004", "L0006"],
            "options": [
                {"label": "A", "evidence_ids": ["L0005"]},
                {"label": "B", "evidence_ids": ["L0005"]},
                {"label": "C", "evidence_ids": ["L0005"]},
                {"label": "D", "evidence_ids": ["L0005"]},
            ],
            "material_evidence_ids": ["L0003"],
            "sub_questions": [
                {"sub_id": "s1", "label": "1", "question_type": "single_choice",
                 "evidence_ids": ["L0004", "L0005"], "materials_used": ["L0003"]},
                {"sub_id": "s2", "label": "2", "question_type": "single_choice",
                 "evidence_ids": ["L0006", "L0007"], "materials_used": ["L0003"]},
            ],
            "answers": [
                {"sub_label": "1", "value": "A", "evidence_ids": ["L0009"]},
                {"sub_label": "2", "value": "B", "evidence_ids": ["L0010"]},
            ],
            "classification": {"unit_type": "composite", "basis": ["A"],
                               "evidence_ids": ["L0002"]},
            "uncertainty": [],
        }]
    }
    result = llm_understanding.understand_document(
        _lines(), subject="测试", call_llm=lambda *a, **k: (json.dumps(reply), {"total_tokens": 1}),
    )
    assert result["invalid_evidence_refs"] == []
    units = result["units"]
    assert len(units) == 1
    u = units[0]
    assert u["unit_type"] == "composite_question"
    assert u["question_numbers"] == [1, 2]
    assert u["classification"]["basis"] == ["A"]
    assert len(u["sub_questions"]) == 2
    assert all(s["materials_used"] == ["U1-M"] for s in u["sub_questions"])
    assert [a["sub_ref"] for a in u["answers"]] == ["s1", "s2"]
    assert [a["value_text"] for a in u["answers"]] == ["A", "B"]


def test_llm_evidence_ids_outside_plane_are_rejected_not_clamped():
    reply = {"units": [{
        "unit_id": "U1", "unit_type": "standalone_question",
        "question_numbers": [1], "question_evidence_ids": ["L9999"],
        "stem_evidence_ids": ["L9999"],
    }]}
    result = llm_understanding.understand_document(
        _lines(), call_llm=lambda *a, **k: (json.dumps(reply), {}),
    )
    assert result["units"] == []
    assert result["invalid_evidence_refs"]


def test_llm_path_handles_essay_instructions_not_as_composite():
    # The LLM, not layout alone, decides that numbered writing notes are one
    # essay rather than two shared-material questions.
    lines = [
        extract.Line(no=1, text="2025天津高考真题英语作文"),
        extract.Line(no=2, text="假如你是李津，请完成写作。"),
        extract.Line(no=3, text="注意："),
        extract.Line(no=4, text="1.词数100左右;"),
        extract.Line(no=5, text="2.开头和结尾已给出，不计入总词数"),
    ]
    reply = {"units": [{
        "unit_id": "U1", "unit_type": "standalone_question",
        "question_numbers": [1], "printed_number": "1",
        "original_question_type": "essay",
        "question_evidence_ids": ["L0001", "L0002", "L0003", "L0004", "L0005"],
        "stem_evidence_ids": ["L0001", "L0002", "L0003", "L0004", "L0005"],
        "answers": [],
        "classification": {"unit_type": "standalone", "basis": []},
    }]}
    result = llm_understanding.understand_document(
        lines, call_llm=lambda *a, **k: (json.dumps(reply), {}),
    )
    assert result["units"] and result["units"][0]["unit_type"] == "standalone_question"
    assert result["units"][0]["original_question_type"] == "essay"
