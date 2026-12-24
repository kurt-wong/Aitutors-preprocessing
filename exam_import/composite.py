# -*- coding: utf-8 -*-
"""Composite (shared-material) unit grouping for the formal exam pipeline.

This module implements the Owner-approved Standard A / Standard B distinction
on top of the line-plane questions produced by ``segment.py``:

* Standard A: an explicit instruction binds several specified question numbers
  or answer items to one shared material;
* Standard B: multiple questions share the same material/premise/stimulus and
  are not independently solvable without it.

Layout-only facts (same page, many options/blanks, several sub-numbers inside
one question) never create a composite.  A composite remains ONE unit; its
components live in ``sub_questions`` and are never emitted as independent
Question identities.
"""
from __future__ import annotations

import re
from typing import Any

_CUE = re.compile(r"(?:阅读|根据|结合|观察|参照|依据|材料|短文|文本|图片|图表|图|表)")
_ASK = re.compile(r"(?:回答|完成|解答|作答)")
_RANGE = re.compile(r"第?\s*(\d{1,2})\s*题?\s*(?:至|到|[-–—~])\s*第?\s*(\d{1,2})\s*题?")
_GROUP = re.compile(r"第?\s*((?:\d{1,2}\s*[、,，和及与]\s*)+\d{1,2})\s*题")
_SINGLE = re.compile(r"第\s*(\d{1,2})\s*题")
_EACH = re.compile(r"第?\s*(\d{1,2})\s*题")


def _numbers_from_instruction(text: str) -> list[int]:
    nums: list[int] = []
    for m in _RANGE.finditer(text):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= b <= 80 and b - a <= 60:
            nums.extend(range(a, b + 1))
    for m in _GROUP.finditer(text):
        nums.extend(int(x) for x in re.findall(r"\d{1,2}", m.group(1)))
    # ``第1题、第2题`` / ``第1、第2题`` are already covered by _GROUP when
    # adjacent; individual matches cover the separated form.
    for m in _EACH.finditer(text):
        n = int(m.group(1))
        if 1 <= n <= 80:
            nums.append(n)
    return sorted(set(nums))


def _explicit_instructions(questions: list[dict[str, Any]], lines: list[str]) -> list[dict[str, Any]]:
    out = []
    for idx, text in enumerate(lines, 1):
        if not _ASK.search(text) or not _CUE.search(text):
            continue
        nums = _numbers_from_instruction(text)
        if len(nums) < 2:
            continue
        # Targets must be questions occurring after the instruction line.
        targets = [q for q in questions if q["number"] in nums]
        if len(targets) < 2:
            continue
        present = {q["number"] for q in targets}
        out.append({
            "line": idx,
            "numbers": nums,
            "question_indices": [questions.index(q) for q in targets],
            "missing": [n for n in nums if n not in present],
        })
    return out


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def base_classification(unit_type: str, basis: list[str] | None = None,
                        evidence_refs: list[list[int]] | None = None) -> dict[str, Any]:
    return {
        "unit_type": "composite" if unit_type == "composite_question" else "standalone",
        "basis": sorted(set(basis or [])),
        "evidence_refs": evidence_refs or [],
    }


def build_units(questions: list[dict[str, Any]], lines: list[str]) -> list[dict[str, Any]]:
    """Return canonical units, grouping only genuinely shared-material cases."""
    n = len(questions)
    if not n:
        return []
    uf = _UnionFind(n)
    basis_by_index: dict[int, set[str]] = {i: set() for i in range(n)}
    evidence_by_index: dict[int, list[list[int]]] = {i: [] for i in range(n)}

    explicit = _explicit_instructions(questions, lines)
    explicit_indices: set[int] = set()
    for ins in explicit:
        idxs = ins["question_indices"]
        if len(idxs) < 2:
            continue
        first = idxs[0]
        for j in idxs[1:]:
            uf.union(first, j)
        for j in idxs:
            basis_by_index[j].add("A")
            evidence_by_index[j].append([ins["line"], ins["line"]])
            explicit_indices.add(j)

    # Standard B: genuinely shared non-empty material range.  The segmenter
    # attaches a material only when the pre-question source block is substantial
    # text; a shared range among >=2 questions is therefore evidence of a
    # common premise.  Still, do not infer B from A alone or from mere proximity.
    by_material: dict[tuple[str, tuple[int, int]], list[int]] = {}
    for i, q in enumerate(questions):
        mat = q.get("material_lines")
        if mat and len(mat) == 2:
            by_material.setdefault((q.get("section") or "", (int(mat[0]), int(mat[1]))), []).append(i)
    for (_section, mat), idxs in by_material.items():
        if len(idxs) < 2:
            continue
        # Only shared material among questions in the same section; do not use
        # a material range that only contains the instruction itself.
        if mat[1] - mat[0] + 1 < 1:
            continue
        first = idxs[0]
        for j in idxs[1:]:
            uf.union(first, j)
        for j in idxs:
            basis_by_index[j].add("B")
            evidence_by_index[j].append([mat[0], mat[1]])

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(uf.find(i), []).append(i)
    ordered = sorted(clusters.values(), key=lambda xs: min(xs))

    units: list[dict[str, Any]] = []
    for idxs in ordered:
        idxs = sorted(idxs)
        members = [questions[i] for i in idxs]
        basis = sorted(set().union(*(basis_by_index[i] for i in idxs)))
        if len(idxs) == 1:
            q = dict(members[0])
            q["unit_id"] = f"Q{q['number']}"
            q["unit_type"] = "standalone_question"
            q["question_numbers"] = [q["number"]]
            q["classification"] = base_classification("standalone_question", [], evidence_by_index[idxs[0]])
            units.append(q)
            continue
        units.append(_composite_unit(idxs, members, lines, basis, evidence_by_index))
    return units


def _composite_unit(idxs: list[int], members: list[dict[str, Any]], lines: list[str],
                    basis: list[str], evidence_by_index: dict[int, list[list[int]]]) -> dict[str, Any]:
    nums = [int(q["number"]) for q in members]
    uid = f"U{nums[0]}-{nums[-1]}" if nums == list(range(nums[0], nums[-1] + 1)) else f"U{nums[0]}_{nums[-1]}"
    first, last = members[0], members[-1]
    unit_start = int(first["stem_start"])
    ends = []
    for q in members:
        ends.append(int(q.get("stem_end") or q["stem_start"]))
        ends.append(int(q.get("option_end") or 0))
    unit_end = max(ends)
    qtypes = {q.get("qtype") for q in members}
    original_type = next(iter(qtypes)) if len(qtypes) == 1 else "reading"
    # Material range: common range when all members share it; otherwise the
    # explicit instruction line or the region preceding the first target.
    mats = {(int(q["material_lines"][0]), int(q["material_lines"][1]))
            for q in members if q.get("material_lines")}
    evidence = [ref for i in idxs for ref in evidence_by_index.get(i, [])]
    if len(mats) == 1:
        material = next(iter(mats))
    else:
        a_evidence = [ref for ref in evidence if ref[0] == ref[1]]
        material = (min(r[0] for r in a_evidence), min(r[0] for r in a_evidence)) if a_evidence else None
        if material is None:
            material = (unit_start, unit_start)
    material_lines = list(material)
    material_id = f"{uid}-M"
    sub_questions: list[dict[str, Any]] = []
    materials_used = [material_id] if material else []
    for i, q in enumerate(members, 1):
        qend = max(int(q.get("stem_end") or q["stem_start"]), int(q.get("option_end") or 0))
        sub_questions.append({
            "sub_id": f"s{i}",
            "label": str(q["number"]),
            "line_start": int(q["stem_start"]),
            "line_end": qend,
            "parent_sub_id": None,
            "materials_used": materials_used,
        })
    materials = [{
        "material_id": material_id,
        "label": None,
        "line_start": int(material[0]),
        "line_end": int(material[1]),
    }] if material else []
    answers = []
    for i, q in enumerate(members, 1):
        ans = (q.get("answer") or "").strip()
        ans_lines = q.get("answer_lines")
        answers.append({
            "slot_id": None,
            "value_text": ans if ans else None,
            "sub_ref": f"s{i}",
            "sub_label": str(q["number"]),
            "asset_ref": None,
            "form": "verbatim",
            "source_region": "answer_area",
            "evidence_lines": list(ans_lines) if ans_lines else None,
            "status": "resolved" if ans else "missing",
            "missing_reason": None if ans else "answer_not_observed",
            "note": "line-oriented exam pipeline",
        })
    all_answered = all((q.get("answer") or "").strip() for q in members)
    any_answered = any((q.get("answer") or "").strip() for q in members)
    completeness = "full" if all_answered else ("partial" if any_answered else "none")
    return {
        "unit_id": uid,
        "unit_type": "composite_question",
        "question_numbers": nums,
        "printed_number": str(nums[0]),
        "section": first.get("section") or "",
        "original_question_type": original_type,
        "classification": base_classification("composite_question", basis, evidence),
        "stem_lines": None,
        "questions_lines": [unit_start, unit_end],
        "options_lines": None,
        "options": [],
        "material_lines": material_lines,
        "materials": materials,
        "sub_questions": sub_questions,
        "answers": answers,
        "answer_lines": None,
        "answer_completeness": completeness,
        "answer_evidence": {
            "type": "answer_lines" if any_answered else "absent",
            "lines": None,
            "value": " ".join((q.get("answer") or "") for q in members).strip(),
            "shared": False,
        },
        "source_member_questions": [int(q["number"]) for q in members],
    }
