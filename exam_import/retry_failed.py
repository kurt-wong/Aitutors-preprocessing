# -*- coding: utf-8 -*-
"""Retry Admission for units that failed in the original import.

Uses the original Manifest/index but skips any unit already present in QCore
(e.g. repaired by the material remediation).  Failures are recorded with their
new reason; nothing is forced to success.
"""
from __future__ import annotations

import argparse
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
OUT = RUN / "remediation"


def source_for(index: dict) -> C.ExamSource:
    fmt = index.get("source_format", "docx")
    rel = index["rel_path"]
    if fmt == "pdf":
        return C.ExamSource(
            exam_id=index["exam_id"], subject=index["subject"], grade="高一",
            semester=index.get("semester", ""), year=index.get("year", ""),
            exam_type=index.get("exam_type", ""),
            source_path=str(ROOT / "Preprocessing" / "original" / "高一" / rel),
            source_format="pdf", source_sha256=index["source_sha256"],
            pdf_path=str(ROOT / "Preprocessing" / "original" / "高一" / rel),
            pdf_sha256=index["source_sha256"],
        )
    return C.ExamSource(
        exam_id=index["exam_id"], subject=index["subject"], grade="高一",
        semester=index.get("semester", ""), year=index.get("year", ""),
        exam_type=index.get("exam_type", ""),
        source_path=str(ROOT / "Preprocessing" / "original" / "高一" / rel),
        source_format=fmt, source_sha256=index["source_sha256"],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db-url", default=os.environ.get("QCORE_DATABASE_URL", ""))
    args = ap.parse_args()
    if not args.db_url:
        raise SystemExit("--db-url required")
    os.environ["QCORE_DATABASE_URL"] = args.db_url

    from question_core.persistence import (
        DatabaseSettings, QuestionCoreRepository, create_db_engine, session_scope,
    )

    engine = create_db_engine(DatabaseSettings.from_env())
    results = []
    counts = Counter()
    for adm_path in ART.glob("*/admission.json"):
        rec = json.loads(adm_path.read_text(encoding="utf-8"))
        if not rec.get("failed"):
            continue
        exam_dir = adm_path.parent
        idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        md = (exam_dir / "source.md").read_text(encoding="utf-8").split("\n")
        if md and md[-1] == "":
            md.pop()
        lines = [extract.Line(no=i + 1, text=t) for i, t in enumerate(md)]
        by_num = {}
        for q in idx.get("gated") or []:
            by_num[int(q["number"])] = q
        source = source_for(idx)
        want = []
        for err in rec.get("errors") or []:
            num = err.get("unit")
            if isinstance(num, int) and num in by_num:
                want.append(num)
        if not want:
            continue
        with session_scope(engine) as session:
            repo = QuestionCoreRepository(session)
            existing = {
                n for s in repo.list_instance_slots(idx["exam_id"], idx["exam_id"])
                for n in (s.question_numbers or ())
            }
            for num in want:
                if num in existing:
                    counts["already_present"] += 1
                    continue
                q = by_num[num]
                try:
                    with session.begin_nested():
                        unit, mapping, ctx = C.build_unit(
                            q, lines, source,
                            run_id=str(__import__("uuid").uuid4()),
                            manifest_sha=idx["manifest_sha256"],
                            md_sha=idx["md_sha256"],
                        )
                        res = C.admit_unit(repo, mapping, ctx)
                        persist = res.get("persist", {})
                        qid = persist.get("question_id") or res.get("question_id")
                        published = False
                        if res.get("admitted") and qid:
                            pub = C.publish_question(repo, qid, acted_by="exam-import-retry")
                            published = bool(pub.get("published"))
                        counts[persist.get("persist", "failed")] += 1
                        results.append({
                            "exam_id": idx["exam_id"], "unit": num,
                            "admitted": res.get("admitted"),
                            "persist": persist.get("persist"),
                            "published": published,
                            "question_id": qid,
                        })
                except Exception as exc:  # noqa: BLE001
                    counts["failed"] += 1
                    results.append({
                        "exam_id": idx["exam_id"], "unit": num,
                        "error": f"{type(exc).__name__}: {exc}",
                    })
    (OUT / "failed_retry.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )
    summary = {"attempted": len(results), "counts": dict(counts)}
    (OUT / "failed_retry_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
