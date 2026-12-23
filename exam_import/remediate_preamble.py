# -*- coding: utf-8 -*-
"""Remove exam-preamble text that was attached as question material.

The independent review flagged 2,622 units whose material contained other
question numbers.  A broader audit shows 7,751 READY units carry the exam front
matter (考生须知/本试卷/答题卡…) as "material" without any reading-passage
marker.  That is not shared material; it is layout furniture and must not be
shown to students as the question's material.

Only preamble material is removed; genuine shared passages (阅读/材料/短文) are
untouched.  Every change is a versioned Revision through the existing importer.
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

PREAMBLE = __import__("re").compile(
    r"(考生须知|注意事项|试卷说明|本试卷|本练习卷|考试时间|考试时长|满分|分值|"
    r"答题卡|条形码|准考证|共\s*\d+\s*页)"
)
PASSAGE = __import__("re").compile(
    r"(阅读下列|阅读下面|阅读材料|阅读短文|材料一|材料二|材料三|短文|"
    r"根据材料|根据短文|回答下列|完成第\s*\d|完形|七选五)"
)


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


def raw_count(path: Path) -> int:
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

    fixes = []
    for man_path in ART.glob("*/manifest.json"):
        try:
            man = json.loads(man_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        md = (man_path.parent / "source.md").read_text(encoding="utf-8").split("\n")
        for u in man.get("units") or []:
            if u.get("status") != "READY_FOR_ADMISSION" or not u.get("material_lines"):
                continue
            ms, me = u["material_lines"]
            txt = "\n".join(md[ms - 1:me])
            if PREAMBLE.search(txt) and not PASSAGE.search(txt):
                fixes.append((man.get("exam_id"), int(u.get("printed_number"))))
    if args.limit:
        fixes = fixes[:args.limit]
    by_exam: dict[str, set[int]] = {}
    for eid, num in fixes:
        by_exam.setdefault(eid, set()).add(num)
    print("preamble units", len(fixes), "exams", len(by_exam), flush=True)

    engine = create_db_engine(DatabaseSettings.from_env())
    results = []
    counts = Counter()
    for eid, numbers in by_exam.items():
        exam_dir = ART / eid
        idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        man = json.loads((exam_dir / "manifest.json").read_text(encoding="utf-8"))
        if raw_count(exam_dir / "source.md") != int(idx["lines"]):
            data = extract.load(source_path(idx))
            lines = data["lines"]
            if len(lines) != int(idx["lines"]):
                counts["line_count_mismatch"] += len(numbers)
                continue
            md_text = "\n".join(ln.text for ln in lines) + "\n"
            (exam_dir / "source.normalized.md").write_text(md_text, encoding="utf-8")
            md_sha = hashlib.sha256(md_text.encode("utf-8")).hexdigest()
            man["canonical_text"] = {"path": "source.normalized.md",
                                     "sha256": md_sha, "lines": len(lines)}
            man["supersedes_manifest_sha256"] = idx["manifest_sha256"]
            man_text = json.dumps(man, ensure_ascii=False, indent=2)
            (exam_dir / "manifest.normalized.json").write_text(man_text, encoding="utf-8")
            man_sha = hashlib.sha256(man_text.encode("utf-8")).hexdigest()
        else:
            md_text = (exam_dir / "source.md").read_text(encoding="utf-8")
            md_sha = idx["md_sha256"]
            man_sha = idx["manifest_sha256"]
            lines = [extract.Line(no=i + 1, text=t) for i, t in
                     enumerate(md_text.split("\n")[:-1])]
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
                q2["material_lines"] = None
                q2["material_text"] = ""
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
                            pub = C.publish_question(repo, qid, acted_by="exam-import-preamble")
                            published = bool(pub.get("published"))
                        counts[persist.get("persist", "failed")] += 1
                        results.append({"exam_id": eid, "unit": num,
                                        "persist": persist.get("persist"),
                                        "published": published,
                                        "revision_id": res.get("revision_id")})
                except Exception as exc:  # noqa: BLE001
                    counts["failed"] += 1
                    results.append({"exam_id": eid, "unit": num,
                                    "error": f"{type(exc).__name__}: {exc}"})
    (OUT / "preamble_corrections.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )
    summary = {"units": len(fixes), "exams": len(by_exam),
               "counts": dict(counts)}
    (OUT / "preamble_corrections_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
