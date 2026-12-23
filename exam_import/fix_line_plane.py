# -*- coding: utf-8 -*-
"""Repair exams whose canonical source line plane drifted from the index.

DOCX table cells can contain Word line breaks (``\\n``).  The original
``source.md`` writer emitted them literally, so ``source.md`` had more lines
than the index and every line number after the first break shifted.  This
module re-extracts the affected exam with line-break normalization, writes a
**new versioned** source plane (``source.normalized.md``) and a versioned
manifest (``manifest.normalized.json``), then re-runs the affected units
through Candidate/Admission/publication.  The original artifacts are kept.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"D:\Project\AITutors")
sys.path.insert(0, str(ROOT / "Preprocessing" / "exam_import"))
sys.path.insert(0, str(ROOT / "Question Core"))

import candidate as C  # noqa: E402
import extract  # noqa: E402

RUN = ROOT / "Question Core" / "runs" / "grade10_exam_import_01"
ART = RUN / "artifacts" / "exams"
SRC = ROOT / "Preprocessing" / "original" / "高一"
DOC_DIR = RUN / "artifacts" / "doc_converted"
OUT = RUN / "remediation"


def source_path(index: dict) -> Path:
    rel = index["rel_path"]
    if index.get("source_format") == "doc":
        return DOC_DIR / (hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16] + ".docx")
    return SRC / rel


def source_for(index: dict) -> C.ExamSource:
    fmt = index.get("source_format", "docx")
    rel = index["rel_path"]
    if fmt == "pdf":
        return C.ExamSource(
            exam_id=index["exam_id"], subject=index["subject"], grade="高一",
            semester=index.get("semester", ""), year=index.get("year", ""),
            exam_type=index.get("exam_type", ""),
            source_path=str(SRC / rel), source_format="pdf",
            source_sha256=index["source_sha256"],
            pdf_path=str(SRC / rel), pdf_sha256=index["source_sha256"],
        )
    return C.ExamSource(
        exam_id=index["exam_id"], subject=index["subject"], grade="高一",
        semester=index.get("semester", ""), year=index.get("year", ""),
        exam_type=index.get("exam_type", ""),
        source_path=str(SRC / rel), source_format=fmt,
        source_sha256=index["source_sha256"],
    )


def raw_line_count(path: Path) -> int:
    md = path.read_text(encoding="utf-8").split("\n")
    if md and md[-1] == "":
        md.pop()
    return len(md)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--db-url", default=os.environ.get("QCORE_DATABASE_URL", ""))
    args = ap.parse_args()
    if not args.db_url:
        raise SystemExit("--db-url required")
    os.environ["QCORE_DATABASE_URL"] = args.db_url

    from question_core.persistence import (
        DatabaseSettings, QuestionCoreRepository, create_db_engine, session_scope,
    )

    corrections = [json.loads(l) for l in (OUT / "material_corrections.jsonl")
                   .read_text(encoding="utf-8").splitlines() if l.strip()]
    corr_by_exam: dict[str, dict[int, dict]] = {}
    for r in corrections:
        if r.get("new_material_lines") is not None or r.get("new_material_lines", "x") is None:
            corr_by_exam.setdefault(r["exam_id"], {})[int(r["number"])] = r
    failed = [json.loads(l) for l in (OUT / "failed_retry.jsonl")
              .read_text(encoding="utf-8").splitlines() if l.strip()]
    failed_by_exam: dict[str, set[int]] = {}
    for r in failed:
        if r.get("error") or not r.get("admitted"):
            failed_by_exam.setdefault(r["exam_id"], set()).add(int(r["unit"]))
    cls = [json.loads(l) for l in (OUT / "material_classification.jsonl")
           .read_text(encoding="utf-8").splitlines() if l.strip()]
    cls_map = {(r["exam_id"], int(r["number"])): r["category"] for r in cls}

    candidates = set(corr_by_exam) | set(failed_by_exam)
    exams = []
    for eid in sorted(candidates):
        exam_dir = ART / eid
        idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        if raw_line_count(exam_dir / "source.md") != int(idx["lines"]):
            exams.append(eid)
    if args.limit:
        exams = exams[:args.limit]
    print("line-plane repair exams", len(exams), flush=True)

    engine = create_db_engine(DatabaseSettings.from_env())
    result = []
    counts = Counter()
    for eid in exams:
        exam_dir = ART / eid
        idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        data = extract.load(source_path(idx))
        lines = data["lines"]
        if len(lines) != int(idx["lines"]):
            counts["count_mismatch_after_fix"] += 1
            result.append({"exam_id": eid, "error": f"line count {len(lines)} != {idx['lines']}"})
            continue
        md_text = "\n".join(ln.text for ln in lines) + "\n"
        (exam_dir / "source.normalized.md").write_text(md_text, encoding="utf-8")
        md_sha = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
        man = json.loads((exam_dir / "manifest.json").read_text(encoding="utf-8"))
        man["canonical_text"] = {"path": "source.normalized.md", "sha256": md_sha,
                                 "lines": len(lines)}
        man["supersedes_manifest_sha256"] = idx["manifest_sha256"]
        man_text = json.dumps(man, ensure_ascii=False, indent=2)
        (exam_dir / "manifest.normalized.json").write_text(man_text, encoding="utf-8")
        man_sha = hashlib.sha256(man_text.encode("utf-8")).hexdigest()
        numbers = set(corr_by_exam.get(eid, {})) | set(failed_by_exam.get(eid, set()))
        by_num = {int(q["number"]): q for q in idx.get("gated") or []}
        source = source_for(idx)
        with session_scope(engine) as session:
            repo = QuestionCoreRepository(session)
            for num in sorted(numbers):
                q = by_num.get(num)
                if q is None:
                    counts["missing_q"] += 1
                    continue
                q2 = dict(q)
                if (eid, num) in corr_by_exam:
                    new = corr_by_exam[eid][num].get("new_material_lines")
                elif cls_map.get((eid, num)) not in (None, "VALID_SHARED_MATERIAL"):
                    new = None
                else:
                    new = q.get("material_lines")
                q2["material_lines"] = new
                q2["material_text"] = (
                    "\n".join(ln.text for ln in lines[int(new[0]) - 1:int(new[1])]) if new else ""
                )
                try:
                    with session.begin_nested():
                        unit, mapping, ctx = C.build_unit(
                            q2, lines, source,
                            run_id=str(__import__("uuid").uuid4()),
                            manifest_sha=man_sha, md_sha=md_sha,
                        )
                        res = C.admit_unit(repo, mapping, ctx)
                        persist = res.get("persist", {})
                        qid = persist.get("question_id") or res.get("question_id")
                        published = False
                        if res.get("admitted") and qid:
                            pub = C.publish_question(repo, qid, acted_by="exam-import-lineplane")
                            published = bool(pub.get("published"))
                        counts[persist.get("persist", "failed")] += 1
                        result.append({
                            "exam_id": eid, "unit": num,
                            "persist": persist.get("persist"),
                            "published": published, "revision_id": res.get("revision_id"),
                        })
                except Exception as exc:  # noqa: BLE001
                    counts["failed"] += 1
                    result.append({"exam_id": eid, "unit": num,
                                   "error": f"{type(exc).__name__}: {exc}"})
    (OUT / "line_plane_corrections.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in result) + "\n",
        encoding="utf-8",
    )
    summary = {"exams": len(exams), "units": len(result), "counts": dict(counts)}
    (OUT / "line_plane_corrections_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
