# -*- coding: utf-8 -*-
"""LLM-driven Question Understanding for the formal Preprocessing line plane.

This is the runnable semantic path required by B-05.  Native extraction still
produces the line plane; the LLM decides document/question structure and
Standard A/Standard B composite units; deterministic code validates evidence
IDs, maps line ranges and sends every unit through the formal Mapper.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

PREPROC_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PREPROC_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

_EVIDENCE = re.compile(r"L\s*(\d{1,6})", re.I)


def build_prompt(lines: list[Any], *, subject: str = "", source_name: str = "") -> str:
    """Build the evidence-only prompt; no secret/config values are included."""
    evidence = "\n".join(
        f"[L{i:04d}] {getattr(ln, 'text', '')}" for i, ln in enumerate(lines, 1)
    )
    return (
        "You are the Question Understanding engine for an AITutors Preprocessing "
        "document. You must understand the whole document and identify every "
        "complete Question unit from the numbered line evidence below.\n\n"
        "Owner-approved Composite rules (both are mandatory):\n"
        "Standard A: an explicit shared-material instruction binds multiple "
        "specified question numbers/answer items (for example '阅读以下材料，回答第1、2题').\n"
        "Standard B: multiple answer items genuinely share one material, premise, "
        "experiment, situation, table or reading text such that they cannot be "
        "understood independently.\n"
        "Not sufficient alone: same page, multiple options, multiple blanks, "
        "inner sub-numbers, or a generic 'read the figure' without shared-material "
        "dependency. If A or B holds, the whole block is ONE composite Question; "
        "never split its internal sub-questions into separate units. If no shared "
        "dependency can be proven, use standalone; keep uncertainty explicit.\n\n"
        "Return STRICT JSON (no Markdown fences) with this shape:\n"
        "{\"units\":[{\n"
        "  \"unit_id\":\"U1\",\n"
        "  \"unit_type\":\"standalone_question|composite_question\",\n"
        "  \"question_numbers\":[1],\n"
        "  \"printed_number\":\"1\",\n"
        "  \"original_question_type\":\"single_choice|multi_choice|fill_blank|short_answer|essay|reading\",\n"
        "  \"section\":\"\",\n"
        "  \"question_evidence_ids\":[\"L0003\"],\n"
        "  \"stem_evidence_ids\":[\"L0003\"],\n"
        "  \"options\":[{\"label\":\"A\",\"evidence_ids\":[\"L0004\"]}],\n"
        "  \"material_evidence_ids\":[],\n"
        "  \"sub_questions\":[{\"sub_id\":\"s1\",\"label\":\"1\","
        "\"question_type\":\"single_choice\",\"evidence_ids\":[\"L0003\"],"
        "\"materials_used\":[]}],\n"
        "  \"answers\":[{\"sub_label\":\"1\",\"value\":\"A\","
        "\"evidence_ids\":[\"L0009\"]}],\n"
        "  \"explanation_evidence_ids\":[],\n"
        "  \"classification\":{\"unit_type\":\"standalone|composite\","
        "\"basis\":[\"A\"|\"B\"],\"evidence_ids\":[]},\n"
        "  \"uncertainty\":[]\n"
        "}]}\n"
        "For every field only cite evidence IDs that exist in the supplied "
        "evidence. Do not invent answer text or source lines. For standalone "
        "units, put the stem/options/answers as above; for composite units, "
        "put every internal sub-question in sub_questions and its answer in "
        "answers with the matching sub_label. For each sub-question, "
        "evidence_ids must contain ONLY that sub-question's own lines (never "
        "the shared material); set materials_used to [] (the program links the "
        "shared material). The top-level unit must remain "
        "one complete Question. Do not output commentary outside JSON.\n\n"
        f"SUBJECT: {subject}\n"
        f"SOURCE: {source_name}\n"
        "EVIDENCE:\n" + evidence
    )


def _line_no(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    m = _EVIDENCE.search(str(value))
    return int(m.group(1)) if m else None


def _ids_to_lines(ids: list[Any], total: int) -> list[int]:
    out = []
    for item in ids or []:
        n = _line_no(item)
        if n is not None and 1 <= n <= total:
            out.append(n)
    return sorted(set(out))


def _range(ids: list[Any], total: int) -> list[int] | None:
    nums = _ids_to_lines(ids, total)
    return [nums[0], nums[-1]] if nums else None


def _norm_question_type(value: Any) -> str:
    raw = str(value or "short_answer").strip().lower()
    mapping = {
        "single": "single_choice", "single_choice": "single_choice",
        "multiple_choice": "multi_choice", "multi_choice": "multi_choice",
        "multi_choice_answer": "multi_choice", "fill_in": "fill_blank",
        "fill_blank": "fill_blank", "essay": "essay", "reading": "reading",
        "short_answer": "short_answer", "composite": "short_answer",
    }
    return mapping.get(raw, raw if raw in {
        "single_choice", "multi_choice", "fill_blank", "short_answer",
        "essay", "reading", "true_false", "numeric", "expression",
    } else "short_answer")


def _normalize_basis(unit: dict[str, Any]) -> list[str]:
    classification = unit.get("classification") or {}
    raw = classification.get("basis") or []
    if isinstance(raw, str):
        raw = [raw]
    basis = sorted({str(x).strip().upper() for x in raw} & {"A", "B"})
    return basis


def map_units_from_llm(
    raw: dict[str, Any],
    lines: list[Any],
    *,
    source_name: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate LLM evidence references and convert JSON into Manifest units.

    Returns (units, invalid_evidence_refs).  Any reference outside the supplied
    line plane is reported and the unit is rejected rather than silently
    clamped or guessed.
    """
    total = len(lines)
    units_out: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []
    raw_units = raw.get("units") if isinstance(raw, dict) else None
    if not isinstance(raw_units, list):
        return [], [{"error": "missing units array"}]
    for index, raw_unit in enumerate(raw_units, 1):
        if not isinstance(raw_unit, dict):
            invalid.append({"unit_index": index, "error": "unit is not an object"})
            continue
        refs: list[tuple[str, Any]] = []
        for key in ("question_evidence_ids", "stem_evidence_ids",
                    "material_evidence_ids", "explanation_evidence_ids"):
            for ref in raw_unit.get(key) or []:
                refs.append((key, ref))
        for opt in raw_unit.get("options") or []:
            for ref in (opt.get("evidence_ids") or []) if isinstance(opt, dict) else []:
                refs.append(("options", ref))
        for sub in raw_unit.get("sub_questions") or []:
            for ref in (sub.get("evidence_ids") or []) if isinstance(sub, dict) else []:
                refs.append(("sub_questions", ref))
        for ans in raw_unit.get("answers") or []:
            for ref in (ans.get("evidence_ids") or []) if isinstance(ans, dict) else []:
                refs.append(("answers", ref))
        for ref in (raw_unit.get("classification") or {}).get("evidence_ids") or []:
            refs.append(("classification", ref))
        bad = [{"field": field, "ref": ref}
               for field, ref in refs if _line_no(ref) is None or not (1 <= _line_no(ref) <= total)]
        if bad:
            invalid.extend({"unit_index": index, "unit_id": raw_unit.get("unit_id"), **b}
                           for b in bad)
            continue

        unit_type_raw = str(raw_unit.get("unit_type") or "standalone_question").strip().lower()
        is_composite = unit_type_raw in {"composite", "composite_question"}
        unit_type = "composite_question" if is_composite else "standalone_question"
        unit_id = str(raw_unit.get("unit_id") or f"U{index}")
        qnums = [int(n) for n in (raw_unit.get("question_numbers") or []) if str(n).isdigit()]
        printed = str(raw_unit.get("printed_number") or (qnums[0] if qnums else index))
        if not qnums and str(printed).isdigit():
            qnums = [int(printed)]
        qtype = _norm_question_type(raw_unit.get("original_question_type"))
        q_ids = raw_unit.get("question_evidence_ids") or raw_unit.get("stem_evidence_ids") or []
        material_ids = raw_unit.get("material_evidence_ids") or []
        material_lines = _range(material_ids, total)
        def _strip_material(ids: list[Any]) -> list[int]:
            nums = _ids_to_lines(ids, total)
            if material_lines:
                nums = [n for n in nums
                        if not (material_lines[0] <= n <= material_lines[1])]
            return nums
        q_nums = _strip_material(q_ids)
        stem_nums = _strip_material(raw_unit.get("stem_evidence_ids") or q_ids)
        if not stem_nums:
            stem_nums = q_nums
        if not q_nums:
            q_nums = list(stem_nums)
        q_lines = [q_nums[0], q_nums[-1]] if q_nums else None
        stem_lines = [stem_nums[0], stem_nums[-1]] if stem_nums else None
        answer_ids = []
        for a in raw_unit.get("answers") or []:
            answer_ids.extend(a.get("evidence_ids") or [])
        answer_lines = _range(answer_ids, total)
        explanation_lines = _range(raw_unit.get("explanation_evidence_ids") or [], total)
        options = []
        for opt in raw_unit.get("options") or []:
            if not isinstance(opt, dict):
                continue
            label = str(opt.get("label") or "").strip()[:1].upper()
            if not label:
                continue
            rng = _range(opt.get("evidence_ids") or [], total)
            if rng:
                options.append({"label": label, "start_line": rng[0], "end_line": rng[1]})
        material_id = f"{unit_id}-M"
        materials = []
        if material_lines:
            materials = [{"material_id": material_id, "label": None,
                          "line_start": material_lines[0], "line_end": material_lines[1]}]
        sub_questions = []
        sub_label_to_id: dict[str, str] = {}
        for si, sub in enumerate(raw_unit.get("sub_questions") or [], 1):
            if not isinstance(sub, dict):
                continue
            sub_nums = _ids_to_lines(sub.get("evidence_ids") or [], total)
            if material_lines:
                sub_nums = [n for n in sub_nums
                            if not (material_lines[0] <= n <= material_lines[1])]
                if not sub_nums:
                    sub_nums = _ids_to_lines(sub.get("evidence_ids") or [], total)
            rng = [sub_nums[0], sub_nums[-1]] if sub_nums else None
            if not rng:
                continue
            label = str(sub.get("label") or si)
            # Prefer the source line that actually starts the printed sub-question;
            # this prevents shared-material evidence from widening sub ranges.
            if label.isdigit():
                for ln in range(max(1, rng[0]), min(total, rng[1]) + 1):
                    if re.match(rf"^\s*{re.escape(label)}\s*[.．、:：]\s*", lines[ln - 1].text):
                        rng = [ln, max(ln, rng[1])]
                        break
            sub_id = str(sub.get("sub_id") or f"s{si}")
            sub_label_to_id[label] = sub_id
            sub_questions.append({
                "sub_id": sub_id,
                "label": label,
                "line_start": rng[0], "line_end": rng[1],
                "parent_sub_id": sub.get("parent_sub_id"),
                "materials_used": [material_id] if material_lines else [],
                "question_type": _norm_question_type(sub.get("question_type")),
            })
        for i, sub in enumerate(sub_questions):
            if i + 1 < len(sub_questions):
                nxt = sub_questions[i + 1]["line_start"]
                if sub["line_end"] >= nxt:
                    sub["line_end"] = max(sub["line_start"], nxt - 1)
        answers = []
        for ans in raw_unit.get("answers") or []:
            if not isinstance(ans, dict):
                continue
            rng = _range(ans.get("evidence_ids") or [], total)
            value = str(ans.get("value") or "").strip()
            answers.append({
                "slot_id": None,
                "value_text": value or None,
                "sub_ref": ans.get("sub_ref") or sub_label_to_id.get(str(ans.get("sub_label") or "")),
                "sub_label": str(ans.get("sub_label") or ""),
                "asset_ref": None,
                "form": "verbatim",
                "source_region": "answer_area",
                "evidence_lines": rng,
                "status": "resolved" if value else "missing",
                "missing_reason": None if value else "answer_not_observed",
                "note": "llm_question_understanding",
            })
        if is_composite:
            if not sub_questions:
                invalid.append({"unit_index": index, "unit_id": unit_id,
                                "error": "composite without sub_questions"})
                continue
            if not answers:
                answers = [{"slot_id": None, "value_text": None, "sub_ref": None,
                            "sub_label": s["label"], "asset_ref": None, "form": "verbatim",
                            "source_region": "answer_area", "evidence_lines": None,
                            "status": "missing", "missing_reason": "answer_not_observed",
                            "note": "llm_question_understanding"} for s in sub_questions]
            all_answered = all((a.get("value_text") or "").strip() for a in answers)
            any_answered = any((a.get("value_text") or "").strip() for a in answers)
            q_lines_from_subs = (
                [min(s["line_start"] for s in sub_questions),
                 max(s["line_end"] for s in sub_questions)]
                if sub_questions else q_lines
            )
            option_nums = [n for o in options
                           for n in range(int(o["start_line"]), int(o["end_line"]) + 1)]
            if not q_nums and option_nums:
                q_nums = option_nums
                q_lines = [min(q_nums), max(q_nums)]
            unit = {
                "unit_id": unit_id, "unit_type": "composite_question",
                "question_numbers": qnums, "printed_number": printed,
                "section": raw_unit.get("section") or "",
                "original_question_type": qtype,
                "classification": {
                    "unit_type": "composite", "basis": _normalize_basis(raw_unit),
                    "evidence_refs": [],
                },
                "stem_lines": None, "questions_lines": q_lines_from_subs,
                "options_lines": None, "options": [],
                "material_lines": material_lines, "materials": materials,
                "sub_questions": sub_questions, "answers": answers,
                "answer_lines": answer_lines, "answer_completeness":
                    "full" if all_answered else ("partial" if any_answered else "none"),
                "explanation_lines": explanation_lines,
                "llm_uncertainty": raw_unit.get("uncertainty") or [],
                "llm_question_type": raw_unit.get("original_question_type"),
            }
            units_out.append(unit)
        else:
            unit = {
                "unit_id": unit_id, "unit_type": "standalone_question",
                "question_numbers": qnums, "printed_number": printed,
                "section": raw_unit.get("section") or "",
                "original_question_type": qtype,
                "classification": {"unit_type": "standalone", "basis": [],
                                   "evidence_refs": []},
                "stem_lines": stem_lines, "questions_lines": q_lines,
                "options_lines": ([min(o["start_line"] for o in options),
                                   max(o["end_line"] for o in options)] if options else None),
                "options": options, "material_lines": material_lines,
                "materials": ([{"material_id": f"{unit_id}-M", "label": None,
                                "line_start": material_lines[0], "line_end": material_lines[1]}]
                              if material_lines else []),
                "sub_questions": [], "answers": answers,
                "answer_lines": answer_lines,
                "answer_completeness": (
                    "full" if answers and all((a.get("value_text") or "").strip() for a in answers)
                    else ("partial" if any((a.get("value_text") or "").strip() for a in answers)
                          else "none")
                ),
                "explanation_lines": explanation_lines,
                "llm_uncertainty": raw_unit.get("uncertainty") or [],
                "llm_question_type": raw_unit.get("original_question_type"),
            }
            units_out.append(unit)
    return units_out, invalid


def understand_document(
    lines: list[Any],
    *,
    subject: str = "",
    source_name: str = "",
    call_llm: Callable[..., tuple[str, dict]] | None = None,
    max_tokens: int = 16000,
    temperature: float = 0.1,
) -> dict[str, Any]:
    """Run the LLM question-understanding path and return validated Manifest units.

    ``call_llm`` is injectable for isolated tests; the production default is the
    existing ``reslice_pipeline.call_llm`` (same provider/config chain).
    """
    from reslice_pipeline import call_llm as production_call_llm, extract_json

    prompt = build_prompt(lines, subject=subject, source_name=source_name)
    if call_llm is None:
        call_llm = production_call_llm
    reply, usage = call_llm(prompt, max_tokens=max_tokens, temperature=temperature)
    parsed = extract_json(reply)
    units, invalid = map_units_from_llm(parsed, lines, source_name=source_name)
    return {
        "units": units,
        "invalid_evidence_refs": invalid,
        "parsed": parsed,
        "usage": usage,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt": prompt,
        "reply": reply,
        "source_name": source_name,
    }
