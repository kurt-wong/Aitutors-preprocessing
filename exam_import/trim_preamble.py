# -*- coding: utf-8 -*-
"""Trim exam-preamble lines from published material, preserving real passages.

A1: MIMO found published materials that still mix exam front matter with a real
reading passage.  This pass removes only the preamble lines at the head/tail of
the material range; if a preamble line sits *inside* the remaining material it
is left untouched and reported as UNCERTAIN (avoid deleting passage content).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(r"D:\Project\AITutors")
RUN = ROOT / "Question Core" / "runs" / "grade10_exam_import_01"
ART = RUN / "artifacts" / "exams"
SRC = ROOT / "Preprocessing" / "original" / "高一"
DOC_DIR = RUN / "artifacts" / "doc_converted"
OUT = RUN / "remediation"
sys.path.insert(0, str(ROOT / "Question Core"))
sys.path.insert(0, str(ROOT / "Preprocessing" / "exam_import"))

import candidate as C  # noqa: E402
import extract  # noqa: E402

STRONG = re.compile(
    r"(考生须知|注意事项|试卷说明|本试卷|本练习卷|考试时间|考试时长|满分|分值|"
    r"答题卡|条形码|准考证|共\s*\d+\s*页|答案.*答题|答题.*无效|"
    r"可能用到的相对原子质量|^\d{4}\s*北京.*(高一|期中|期末|月考|考试))"
)
TITLE = re.compile(r"^\d{4}.*(高一|期中|期末|月考|考试|调研|模拟|质量|检测|统考|联考)")
SUBJ = re.compile(
    r"^(语\s*文|数\s*学|英\s*语|物\s*理|化\s*学|生\s*物|历\s*史|地\s*理|政\s*治)"
    r"(\s*[（(].*)?$"
)
DATE = re.compile(r"^\d{4}[.\-年]")
SECT = re.compile(
    r"^([一二三四五六七八九十]+\s*[、.．]|第\s*[一二三四五六七八九十ⅠⅡ]+\s*(部分|卷|节)|"
    r"[（(][一二三四五六七八九十]+[）)]|本部分共|每小题|请阅读|"
    r"阅读下面材料，完成|阅读下列)"
)


def is_preamble(text: str) -> bool:
    return bool(
        STRONG.search(text) or TITLE.search(text) or SUBJ.match(text)
        or DATE.match(text) or SECT.match(text)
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--db-url", default=os.environ.get("QCORE_DATABASE_URL", ""))
    args = ap.parse_args()
    if not args.db_url:
        raise SystemExit("--db-url required")
    os.environ["QCORE_DATABASE_URL"] = args.db_url

    import psycopg2
    from question_core.persistence import (
        DatabaseSettings, QuestionCoreRepository, create_db_engine, session_scope,
    )

    conn = psycopg2.connect(
        host="127.0.0.1", port=55432, user="qcore_app",
        password="ANlmHgc0Om8sxeuJNPX8UIn6t9bp", dbname="qcore_six_subject_accept_01",
    )
    cur = conn.cursor()
    cur.execute(
        """with latest as (
             select distinct on (question_id) question_id, snapshot
             from qcore_state_history order by question_id, position desc)
           select i.question_id, i.source_document_id, i.printed_number,
                  r.payload->'content'->'materials',
                  r.payload->'content'->'bodies'->0->'stem_blocks'->0->>'line_start'
           from latest s
           join qcore_revisions r on r.question_id=s.question_id
                and r.revision_id=(s.snapshot->>'revision_id')::uuid
           join qcore_question_instances i on i.question_id=s.question_id
                and i.revision_id=r.revision_id
           where s.snapshot->>'publication'='published'
             and jsonb_array_length(coalesce(r.payload->'content'->'materials','[]'))>0"""
    )
    rows = cur.fetchall()
    jobs = []
    for qid, exam, pn, mats, stem_line in rows:
        lines = []
        for m in mats:
            for b in m.get("blocks", []):
                t = (b.get("text") or "").strip()
                if t:
                    lines.append((b.get("line_start") or 0, t))
        if not any(is_preamble(t) for _, t in lines):
            continue
        jobs.append((qid, exam, pn, stem_line, lines))
    if args.limit:
        jobs = jobs[:args.limit]
    print("preamble-trim candidates", len(jobs), flush=True)

    engine = create_db_engine(DatabaseSettings.from_env())
    counts = Counter()
    results = []
    for qid, exam, pn, stem_line, lines in jobs:
        exam_dir = ART / exam
        try:
            idx = json.loads((exam_dir / "index.json").read_text(encoding="utf-8"))
        except Exception:
            counts["missing_index"] += 1
            continue
        # source plane: prefer the normalized plane if the exam has one
        norm = exam_dir / "source.normalized.md"
        if norm.exists():
            texts = norm.read_text(encoding="utf-8").split("\n")
            md_sha = hashlib.sha256(norm.read_text(encoding="utf-8").encode()).hexdigest()
            man_sha = idx["manifest_sha256"]
        else:
            texts = (exam_dir / "source.md").read_text(encoding="utf-8").split("\n")
            if texts and texts[-1] == "":
                texts.pop()
            md_sha = idx["md_sha256"]
            man_sha = idx["manifest_sha256"]
        if texts and texts[-1] == "":
            texts.pop()
        candidates = [q for q in idx.get("gated") or []
                      if int(q["number"]) == int(pn)
                      and int(q["stem_start"]) == int(stem_line)]
        if not candidates:
            counts["missing_q"] += 1
            results.append({"qid": qid, "status": "missing_q"})
            continue
        q = candidates[0]
        span = [min(l for l, _ in lines), max(l for l, _ in lines)]
        # classify by source line text, not by block text
        pre = [i for i in range(span[0], span[1] + 1)
               if 1 <= i <= len(texts) and is_preamble(texts[i - 1].strip())]
        non = [i for i in range(span[0], span[1] + 1)
               if 1 <= i <= len(texts) and texts[i - 1].strip()
               and not is_preamble(texts[i - 1].strip())]
        if not non:
            new = None
        else:
            ns, ne = min(non), max(non)
            interior = [i for i in pre if ns < i < ne]
            if interior:
                # Keep the range (it contains the real passage) but build the
                # Material blocks without the interior preamble lines.
                counts["interior_fixed"] += 1
                results.append({"qid": qid, "status": "interior_fixed",
                                "lines": interior})
            new = (ns, ne)
        old = (span[0], span[1])
        skip = set(i for i in pre if new and new[0] < i < new[1])
        if new == old and not skip:
            continue
        q2 = dict(q)
        q2["material_lines"] = list(new) if new else None
        q2["material_text"] = "\n".join(texts[i - 1] for i in range(new[0], new[1] + 1)) if new else ""
        src = source_for(idx)
        try:
            with session_scope(engine) as session:
                repo = QuestionCoreRepository(session)
                unit, mapping, ctx = C.build_unit(
                    q2, [extract.Line(no=i + 1, text=t) for i, t in enumerate(texts)],
                    src, run_id=str(__import__("uuid").uuid4()),
                    manifest_sha=man_sha, md_sha=md_sha,
                    material_skip_lines=skip or None,
                )
                res = C.admit_unit(repo, mapping, ctx)
                persist = res.get("persist", {})
                if res.get("admitted"):
                    C.publish_question(repo, persist.get("question_id") or qid,
                                       acted_by="exam-import-a1")
                counts[persist.get("persist", "failed")] += 1
                results.append({"qid": qid, "status": "ok",
                                "old": old, "new": list(new) if new else None,
                                "persist": persist.get("persist")})
        except Exception as exc:  # noqa: BLE001
            counts["failed"] += 1
            results.append({"qid": qid, "status": "error",
                            "error": f"{type(exc).__name__}: {exc}"})
    (OUT / "preamble_trim.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in results) + "\n",
        encoding="utf-8",
    )
    summary = {"candidates": len(jobs), "counts": dict(counts)}
    (OUT / "preamble_trim_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
