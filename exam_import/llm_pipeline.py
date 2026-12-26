# -*- coding: utf-8 -*-
"""Runnable LLM semantic pipeline for B-05.

Example (isolated sample, no production DB):
    python exam_import/llm_pipeline.py --source path/to/file.docx \
        --output .workspaces/phase-b/evidence/llm-sample --subject 英语

The native extractor builds the line plane; the LLM performs document and
question understanding; deterministic validation maps evidence IDs to lines;
the formal QCore Mapper (and in-memory Admission) consumes the resulting
Manifest units. No QCore DB is written by this command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

PREPROC_ROOT = Path(__file__).resolve().parents[1]
if str(PREPROC_ROOT / "exam_import") not in sys.path:
    sys.path.insert(0, str(PREPROC_ROOT / "exam_import"))

import candidate as C  # noqa: E402
import extract  # noqa: E402
import llm_understanding  # noqa: E402


def run_source(
    source_path: str | Path,
    output_dir: str | Path,
    *,
    subject: str = "",
    grade: str = "高中",
    call_llm=None,
    max_tokens: int = 16000,
    temperature: float = 0.1,
    map_and_admit: bool = True,
) -> dict[str, Any]:
    path = Path(source_path)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    data = extract.load(path)
    lines = data["lines"]
    result = llm_understanding.understand_document(
        lines,
        subject=subject,
        source_name=path.name,
        call_llm=call_llm,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    units = result["units"]
    source_sha = hashlib.sha256(path.read_bytes()).hexdigest()
    md_text = "\n".join(ln.text for ln in lines) + "\n"
    md_sha = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
    (out / "source.md").write_text(md_text, encoding="utf-8")
    manifest = {
        "schema": "exam-import-manifest/1",
        "exam_id": path.stem,
        "subject": subject,
        "grade": grade,
        "source": {
            "path": str(path), "sha256": source_sha,
            "format": data.get("source_format", path.suffix.lstrip(".")),
            "image": data.get("source_image"),
        },
        "source_structure": data.get("stats", {}),
        "degraded": bool(data.get("degraded")),
        "canonical_text": {"path": "source.md", "sha256": md_sha, "lines": len(lines)},
        "units": units,
        "llm": {
            "path": "llm_question_understanding",
            "prompt_sha256": result["prompt_sha256"],
            "usage": result.get("usage"),
            "invalid_evidence_refs": result.get("invalid_evidence_refs", []),
            "unit_count": len(units),
        },
    }
    man_text = json.dumps(manifest, ensure_ascii=False, indent=2)
    (out / "manifest.json").write_text(man_text, encoding="utf-8")
    man_sha = hashlib.sha256(man_text.encode("utf-8")).hexdigest()
    # Optional OI-029-03 knowledge-candidate stage: keep the formal
    # Question/Composite manifest intact and emit one candidate file per unit
    # only when explicitly enabled.
    if os.environ.get("OI029_KNOWLEDGE_CANDIDATES") == "1":
        try:
            from exam_import.knowledge_candidates import produce as produce_knowledge
        except Exception:  # direct-script execution
            from knowledge_candidates import produce as produce_knowledge
        for unit in units:
            try:
                produce_knowledge(
                    out / "manifest.json",
                    out / "source.md",
                    str(unit.get("unit_id")),
                    question_id="",
                    revision_id="",
                    output=out / f"knowledge-candidate-{unit.get('unit_id')}.json",
                )
            except Exception as exc:  # keep manifest production non-blocking
                (out / f"knowledge-candidate-{unit.get('unit_id')}.error.json").write_text(
                    json.dumps({"unit_id": unit.get("unit_id"), "error": str(exc)}, ensure_ascii=False),
                    encoding="utf-8",
                )
    (out / "llm-meta.json").write_text(json.dumps({
        "prompt_sha256": result["prompt_sha256"],
        "usage": result.get("usage"),
        "invalid_evidence_refs": result.get("invalid_evidence_refs", []),
        "unit_count": len(units),
        "source_sha256": source_sha,
        "source_format": data.get("source_format", path.suffix.lstrip(".")),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    # Local evidence only; prompts contain source text, never credentials.
    (out / "llm-prompt.txt").write_text(result.get("prompt") or "", encoding="utf-8")
    (out / "llm-reply.txt").write_text(result.get("reply") or "", encoding="utf-8")

    outcome: dict[str, Any] = {
        "source": str(path),
        "output": str(out),
        "units": len(units),
        "composite_units": sum(1 for u in units if u.get("unit_type") == "composite_question"),
        "invalid_evidence_refs": result.get("invalid_evidence_refs", []),
        "usage": result.get("usage"),
        "unit_results": [],
    }
    if map_and_admit:
        source = C.ExamSource(
            exam_id=path.stem, subject=subject, grade=grade, semester="", year="",
            exam_type="", source_path=str(path),
            source_format=data.get("source_format", path.suffix.lstrip(".")),
            source_sha256=source_sha,
            pdf_path=str(path) if data.get("source_format") == "pdf" else None,
            pdf_sha256=source_sha if data.get("source_format") == "pdf" else None,
        )
        for unit in units:
            try:
                _u, mapping, ctx = C.build_manifest_unit(
                    unit, lines, source, str(uuid.uuid4()), man_sha, md_sha
                )
                from strict_adapter.admission import admit
                res = admit(mapping, ctx)
                outcome["unit_results"].append({
                    "unit_id": unit.get("unit_id"),
                    "unit_type": unit.get("unit_type"),
                    "mapped": True,
                    "admitted": bool(res.admitted),
                    "reason": res.admission_reason,
                    "content_hash": res.content_hash,
                })
            except Exception as exc:  # noqa: BLE001 - record fail-closed per unit
                outcome["unit_results"].append({
                    "unit_id": unit.get("unit_id"),
                    "unit_type": unit.get("unit_type"),
                    "mapped": False,
                    "admitted": False,
                    "error": f"{type(exc).__name__}: {exc}",
                })
    return outcome


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--subject", default="")
    ap.add_argument("--grade", default="高中")
    ap.add_argument("--max-tokens", type=int, default=16000)
    ap.add_argument("--temperature", type=float, default=0.1)
    ap.add_argument("--no-map", action="store_true")
    args = ap.parse_args()
    result = run_source(
        args.source, args.output, subject=args.subject, grade=args.grade,
        max_tokens=args.max_tokens, temperature=args.temperature,
        map_and_admit=not args.no_map,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
