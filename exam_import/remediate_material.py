# -*- coding: utf-8 -*-
"""Repair invalid/preamble material associations with versioned Revisions.

For every classified unit:
  * INVALID_CROSS_QUESTION_MATERIAL -> recompute an adjacent genuine passage;
    if none, drop the bad material association.
  * MATERIAL_BOUNDARY_TOO_BROAD    -> drop exam-preamble-as-material.
  * MATERIAL_UNCERTAIN             -> drop (fail closed).
  * VALID_SHARED_MATERIAL          -> untouched.

The original Manifest is never overwritten; corrections are written to
``manifest.remediation.json`` and routed through the existing Candidate /
Admission / publication workflow (a new Revision is appended, the previously
published Revision is withdrawn by the importer).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import traceback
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
OUT = RUN / "remediation"

QNUM = re.compile(r"^\s*(\d{1,3})\s*[.．、]\s*")
SECTION = re.compile(r"^\s*(?:[一二三四五六七八九十]+\s*[、.．]|第\s*[一二三四五六七八九十ⅠⅡ]+\s*(?:部分|卷|节)|[（(][一二三四五六七八九十]+[）)])")
PREAMBLE = re.compile(
    r"(考生须知|注意事项|试卷说明|本试卷|本练习卷|考试时间|考试时长|满分|分值|"
    r"答题卡|条形码|准考证|共\s*\d+\s*页|^\d{4}.*(高一|期中|期末|月考|考试))"
)
INSTR = re.compile(
    r"^(答题|考试|考生|本试卷|本练习|试卷|答案|姓名|班级|学校|准考证|条形码|请|注意|所有|使用)"
)


def unit_range(u: dict) -> tuple[int, int] | None:
    ql = u.get("questions_lines")
    if ql and len(ql) == 2:
        return int(ql[0]), int(ql[1])
    sl = u.get("stem_lines")
    if sl and len(sl) == 2:
        oe = u.get("options_lines")
        return int(sl[0]), int(oe[1]) if oe else int(sl[1])
    return None


def adjacent_text(lines: list[str], stem_start: int,
                  other_ranges: list[tuple[int, int]]) -> tuple[tuple[int, int] | None, str]:
    """Closest contiguous non-empty block above the question, if it is a
    genuine passage (not preamble, not another question, no question lines)."""
    block: list[str] = []
    i = stem_start - 1
    while i >= 1:
        ln = lines[i - 1]
        if not ln.strip():
            break
        if any(a <= i <= b for a, b in other_ranges):
            break
        if SECTION.match(ln) or PREAMBLE.search(ln):
            break
        m = QNUM.match(ln)
        if m:
            rest = ln[m.end():].strip()
            if len(rest) >= 8 and not INSTR.match(rest):
                break  # another question's stem
        block.append(ln)
        if len(block) >= 60:
            break
        i -= 1
    block.reverse()
    if len(block) < 2:
        return None, ""
    text = "\n".join(block).strip()
    if len(text) < 80:
        return None, ""
    return (i + 1, i + len(block)), text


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--db-url", default=os.environ.get("QCORE_DATABASE_URL", ""))
    args = ap.parse_args()
    if not args.dry_run and not args.db_url:
        raise SystemExit("--db-url or QCORE_DATABASE_URL required")

    from question_core.persistence import (
        DatabaseSettings, QuestionCoreRepository, create_db_engine, session_scope,
    )

    rows = [json.loads(l) for l in (OUT / "material_classification.jsonl")
            .read_text(encoding="utf-8").splitlines() if l.strip()]
    fix_rows = [r for r in rows if r["category"] != "VALID_SHARED_MATERIAL"]
    if args.limit:
        fix_rows = fix_rows[:args.limit]
    by_exam: dict[str, list[dict]] = {}
    for r in fix_rows:
        by_exam.setdefault(r["exam_id"], []).append(r)
    print("exams", len(by_exam), "units", len(fix_rows), flush=True)

    engine = None
    if not args.dry_run:
        os.environ["QCORE_DATABASE_URL"] = args.db_url
        engine = create_db_engine(DatabaseSettings.from_env())

    results = []
    counts = Counter()
    for eid, fixes in by_exam.items():
        exam_dir = ART / eid
        idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        raw_md = (exam_dir / "source.md").read_text(encoding="utf-8")
        texts = raw_md.split("\n")
        if texts and texts[-1] == "":
            texts.pop()
        lines = [extract.Line(no=i + 1, text=t) for i, t in enumerate(texts)]
        man = json.loads((exam_dir / "manifest.json").read_text(encoding="utf-8"))
        units = man.get("units") or []
        ranges = [r for u in units if (r := unit_range(u))]
        by_num = {int(q["number"]): q for q in idx.get("gated") or []}
        source = source_for(idx)
        corrections = []
        if engine is not None:
            with session_scope(engine) as session:
                repo = QuestionCoreRepository(session)
                for fix in fixes:
                    num = int(fix["number"])
                    q = by_num.get(num)
                    if q is None:
                        counts["missing_q"] += 1
                        continue
                    old = q.get("material_lines")
                    if fix["category"] == "INVALID_CROSS_QUESTION_MATERIAL":
                        new, text = adjacent_text(texts, int(q["stem_start"]), ranges)
                    else:
                        new, text = None, ""
                    q2 = dict(q)
                    q2["material_lines"] = list(new) if new else None
                    q2["material_text"] = text
                    try:
                        with session.begin_nested():
                            unit, mapping, ctx = C.build_unit(
                                q2, lines, source,
                                run_id=str(__import__("uuid").uuid4()),
                                manifest_sha=idx["manifest_sha256"],
                                md_sha=idx["md_sha256"],
                            )
                            res = C.admit_unit(repo, mapping, ctx)
                            persist = res.get("persist", {})
                            qid = persist.get("question_id") or res.get("question_id")
                            published = False
                            if res.get("admitted") and qid:
                                pub = C.publish_question(repo, qid, acted_by="exam-import-remediation")
                                published = bool(pub.get("published"))
                            counts[persist.get("persist", "failed")] += 1
                            if not res.get("admitted"):
                                counts["failed"] += 1
                            corrections.append({
                                "exam_id": eid,
                                "unit_id": unit["unit_id"],
                                "number": num,
                                "category": fix["category"],
                                "old_material_lines": old,
                                "new_material_lines": list(new) if new else None,
                                "new_material_text": text,
                                "question_id": qid,
                                "revision_id": res.get("revision_id"),
                                "persist": persist.get("persist"),
                                "published": published,
                                "admitted": res.get("admitted"),
                            })
                    except Exception as exc:  # noqa: BLE001
                        counts["failed"] += 1
                        corrections.append({
                            "exam_id": eid, "unit_id": f"Q{num}", "number": num,
                            "category": fix["category"],
                            "error": f"{type(exc).__name__}: {exc}",
                        })
        (exam_dir / "manifest.remediation.json").write_text(
            json.dumps({
                "schema": "exam-import-manifest-remediation/1",
                "exam_id": eid,
                "source_manifest_sha256": idx["manifest_sha256"],
                "corrections": corrections,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        results.extend(corrections)

    (OUT / "material_corrections.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )
    summary = {"exams": len(by_exam), "units": len(fix_rows),
               "counts": dict(counts),
               "corrections": len(results)}
    (OUT / "material_corrections_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
