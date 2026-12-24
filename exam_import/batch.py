# -*- coding: utf-8 -*-
"""Batch pipeline: parse all grade-10 DOCX exams, then admit gated questions.

Phases
------
parse : extract + segment + gate every DOCX; write per-exam Manifest, canonical
        source text and an index record.  No database writes.
admit : for every exam index with READY_FOR_ADMISSION units, build the contract
        Candidate, run the existing content audit + admission, persist, and
        publish the admitted revision through the state machine.

Artifacts live under ``<run>/artifacts/exams/<exam_id>/`` and are resumable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(os.environ.get("AITUTORS_ROOT", r"D:\Project\AITutors"))
PREPROC_ROOT = Path(__file__).resolve().parents[1]
QCORE_ROOT = Path(os.environ.get("QCORE_ROOT", str(ROOT / "Question Core")))
sys.path.insert(0, str(PREPROC_ROOT / "exam_import"))
sys.path.insert(0, str(QCORE_ROOT))

import candidate as C  # noqa: E402
import extract  # noqa: E402
import segment  # noqa: E402

SRC = Path(os.environ.get("AITUTORS_EXAM_SRC", str(ROOT / "Preprocessing" / "original" / "高一")))
RUN = Path(os.environ.get("AITUTORS_EXAM_RUN_DIR", str(ROOT / "Question Core" / "runs" / "grade10_exam_import_01")))
ART = RUN / "artifacts" / "exams"
DOC_DIR = RUN / "artifacts" / "doc_converted"
INV = Path(os.environ.get("AITUTORS_EXAM_INV", str(RUN / "inventory" / "inventory.sqlite3")))
EXAM_SUBJECTS = {"语文", "数学", "英语", "物理", "化学", "生物", "历史", "地理", "政治"}


def exam_id_for(rel: str, subject: str) -> str:
    return f"g10-{subject}-{hashlib.sha1(rel.encode('utf-8')).hexdigest()[:14]}"


def exam_meta(rel: str) -> dict:
    parts = rel.split("/")
    year = parts[0] if parts else ""
    exam_type = parts[1] if len(parts) > 1 else ""
    subject = parts[2] if len(parts) > 2 else ""
    semester = ""
    if "上" in exam_type:
        semester = "上"
    elif "下" in exam_type:
        semester = "下"
    return {"year": year, "exam_type": exam_type, "subject": subject,
            "semester": semester}


def parse_one(job: tuple) -> dict:
    rel, sha, subject, fmt = job
    try:
        if fmt == "doc":
            conv = DOC_DIR / (hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16] + ".docx")
            if not conv.exists():
                return {"exam_id": None, "rel_path": rel, "questions": 0, "ready": 0,
                        "degraded": None, "error": "no_converted_docx"}
            path = conv
        else:
            path = SRC / rel
        data = extract.load(path)
        lines = data["lines"]
        parsed = segment.segment(lines, subject)
        meta = exam_meta(rel)
        eid = exam_id_for(rel, subject)
        outdir = ART / eid
        outdir.mkdir(parents=True, exist_ok=True)

        units = []
        gated = []
        gated_composite = []
        reasons_counter: Counter = Counter()
        parsed_units = parsed.get("units") or []
        composite_numbers = set()
        for u in parsed_units:
            if u.get("unit_type") != "composite_question":
                continue
            reasons = C.gate_composite_reasons(u, lines)
            for r in reasons:
                reasons_counter[r] += 1
            u["status"] = "READY_FOR_ADMISSION" if not reasons else "NEEDS_REVIEW"
            u["reasons"] = reasons
            units.append(u)
            composite_numbers.update(int(n) for n in u.get("question_numbers") or [])
            if not reasons:
                gated_composite.append(u)
        for q in parsed["questions"]:
            if int(q["number"]) in composite_numbers:
                continue
            reasons = C.gate_reasons(q, lines)
            for r in reasons:
                reasons_counter[r] += 1
            u = C.unit_summary(q)
            u["status"] = "READY_FOR_ADMISSION" if not reasons else "NEEDS_REVIEW"
            u["reasons"] = reasons
            units.append(u)
            if not reasons:
                gated.append(q)

        md_text = "\n".join(ln.text for ln in lines) + "\n"
        md_path = outdir / "source.md"
        md_path.write_text(md_text, encoding="utf-8")
        md_sha = hashlib.sha256(md_text.encode("utf-8")).hexdigest()

        manifest = {
            "schema": "exam-import-manifest/1",
            "exam_id": eid,
            "subject": subject,
            "grade": "高一",
            "year": meta["year"],
            "exam_type": meta["exam_type"],
            "semester": meta["semester"],
            "source": {"path": rel, "sha256": sha, "format": fmt},
            "source_structure": data.get("stats", {}) if fmt == "docx" else {
                "pages": data.get("pages"), "pdf_kind": data.get("kind")},
            "degraded": bool(data.get("degraded")),
            "canonical_text": {"path": "source.md", "sha256": md_sha,
                               "lines": len(lines)},
            "exam_flags": parsed.get("flags", []),
            "answer_section": parsed.get("answer_section"),
            "stats": parsed.get("stats", {}),
            "units": units,
        }
        man_path = outdir / "manifest.json"
        man_text = json.dumps(manifest, ensure_ascii=False, indent=2)
        man_path.write_text(man_text, encoding="utf-8")
        man_sha = hashlib.sha256(man_text.encode("utf-8")).hexdigest()

        index = {
            "exam_id": eid,
            "rel_path": rel,
            "subject": subject,
            **meta,
            "source_format": fmt,
            "source_sha256": sha,
            "pdf_kind": data.get("kind") if fmt == "pdf" else None,
            "md_sha256": md_sha,
            "manifest_sha256": man_sha,
            "lines": len(lines),
            "degraded": bool(data.get("degraded")),
            "questions": len(parsed["questions"]),
            "with_answer": parsed.get("stats", {}).get("with_answer", 0),
            "units": len(units),
            "ready": len(gated) + len(gated_composite),
            "composite_units": sum(1 for u in units if u.get("unit_type") == "composite_question"),
            "status": "TEACHER_VERSION" if parsed.get("stats", {}).get("with_answer", 0) else "NO_ANSWER",
            "exam_flags": parsed.get("flags", []),
            "reasons": dict(reasons_counter),
            "gated": gated,
            "gated_composite": gated_composite,
        }
        (outdir / "index.json").write_text(
            json.dumps(index, ensure_ascii=False), encoding="utf-8"
        )
        return {"exam_id": eid, "rel_path": rel, "questions": len(parsed["questions"]),
                "ready": len(gated), "degraded": bool(data.get("degraded")),
                "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"exam_id": None, "rel_path": rel, "questions": 0, "ready": 0,
                "degraded": None, "error": f"{type(exc).__name__}: {exc}"}


def _list_docx() -> list[tuple[str, str, str, str]]:
    import sqlite3

    con = sqlite3.connect(INV)
    rows = con.execute(
        "select rel_path, sha256, path_subject from files "
        "where ext='.docx' and path_subject in (%s) "
        "and path_year not in ('教材','教辅') order by rel_path"
        % ",".join("?" * len(EXAM_SUBJECTS)),
        sorted(EXAM_SUBJECTS),
    ).fetchall()
    return [(r[0], r[1], r[2], "docx") for r in rows]


def _list_pdf_only(kinds: tuple[str, ...] = ("text",)) -> list[tuple[str, str, str, str]]:
    import pairing

    return pairing.pdf_only_rows(INV, kinds=kinds)


def _list_docs() -> list[tuple[str, str, str, str]]:
    import sqlite3

    con = sqlite3.connect(INV)
    rows = con.execute(
        "select rel_path, sha256, path_subject from files "
        "where ext='.doc' and path_subject in (%s) "
        "and path_year not in ('教材','教辅') order by rel_path"
        % ",".join("?" * len(EXAM_SUBJECTS)),
        sorted(EXAM_SUBJECTS),
    ).fetchall()
    return [(r[0], r[1], r[2], "doc") for r in rows]


def _list_images() -> list[tuple[str, str, str, str]]:
    import sqlite3

    exts = (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp")
    con = sqlite3.connect(INV)
    marks = ",".join("?" * len(exts))
    subject_marks = ",".join("?" * len(EXAM_SUBJECTS))
    rows = con.execute(
        "select rel_path, sha256, path_subject, ext from files "
        f"where ext in ({marks}) and path_subject in ({subject_marks}) "
        "and path_year not in ('教材','教辅') order by rel_path",
        (*exts, *sorted(EXAM_SUBJECTS)),
    ).fetchall()
    return [(r[0], r[1], r[2], r[3].lstrip(".")) for r in rows]


def phase_parse(workers: int, limit: int | None, jobs: list[tuple]) -> None:
    if limit:
        jobs = jobs[:limit]
    print(f"parse files: {len(jobs)}", flush=True)
    done = 0
    errors = 0
    ready = 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(parse_one, job): job for job in jobs}
        for fut in as_completed(futs):
            rec = fut.result()
            done += 1
            ready += rec["ready"]
            if rec["error"]:
                errors += 1
                if errors <= 5:
                    print("ERR", rec["rel_path"], rec["error"], flush=True)
            if done % 200 == 0:
                print(f"parse {done}/{len(jobs)} ready={ready} errors={errors}", flush=True)
    print(f"parse done {done} ready={ready} errors={errors}", flush=True)


# ---------------------------------------------------------------------------
# admit phase
# ---------------------------------------------------------------------------
_ENGINE = None


def _init_worker(db_url: str) -> None:
    global _ENGINE
    os.environ["QCORE_DATABASE_URL"] = db_url
    from question_core.persistence import DatabaseSettings, create_db_engine

    _ENGINE = create_db_engine(DatabaseSettings.from_env())


def admit_one(index_path: str, db_url: str, publish: bool = False) -> dict:
    from question_core.persistence import QuestionCoreRepository, session_scope

    global _ENGINE
    if _ENGINE is None:
        _init_worker(db_url)
    index = json.loads(Path(index_path).read_text(encoding="utf-8"))
    eid = index["exam_id"]
    gated = index.get("gated") or []
    gated_composite = index.get("gated_composite") or []
    outdir = Path(index_path).parent
    result_path = outdir / "admission.json"
    if result_path.exists() and not gated and not gated_composite:
        return {"exam_id": eid, "admitted": 0, "published": 0, "failed": 0,
                "duplicate": 0, "skipped": True}
    raw_md = (outdir / "source.md").read_text(encoding="utf-8")
    md_lines = raw_md.split("\n")
    if md_lines and md_lines[-1] == "":
        md_lines.pop()
    lines = [extract.Line(no=i + 1, text=t) for i, t in enumerate(md_lines)]
    fmt = index.get("source_format", "docx")
    if fmt == "pdf":
        source = C.ExamSource(
            exam_id=eid, subject=index["subject"], grade="高一",
            semester=index.get("semester", ""), year=index.get("year", ""),
            exam_type=index.get("exam_type", ""),
            source_path=str(SRC / index["rel_path"]), source_format="pdf",
            source_sha256=index["source_sha256"],
            pdf_path=str(SRC / index["rel_path"]),
            pdf_sha256=index["source_sha256"],
        )
    else:
        source = C.ExamSource(
            exam_id=eid, subject=index["subject"], grade="高一",
            semester=index.get("semester", ""), year=index.get("year", ""),
            exam_type=index.get("exam_type", ""),
            source_path=str(SRC / index["rel_path"]), source_format=fmt,
            source_sha256=index["source_sha256"],
        )
    counts = Counter()
    errors = []
    with session_scope(_ENGINE) as session:
        repo = QuestionCoreRepository(session)
        for q in gated:
            try:
                with session.begin_nested():
                    unit, mapping, ctx = C.build_unit(
                        q, lines, source,
                        run_id=str(__import__("uuid").uuid4()),
                        manifest_sha=index["manifest_sha256"],
                        md_sha=index["md_sha256"],
                    )
                    res = C.admit_unit(repo, mapping, ctx)
                    persist = res.get("persist", {})
                    qid = persist.get("question_id") or res.get("question_id")
                    if persist.get("persist") == "skipped_duplicate":
                        counts["duplicate"] += 1
                    elif res.get("admitted") and qid:
                        counts["admitted"] += 1
                    else:
                        counts["failed"] += 1
                        errors.append({"unit": unit["unit_id"], "reason": res.get("reason")})
                        continue
                    if qid and publish:
                        pub = C.publish_question(repo, qid, acted_by="exam-import")
                        if pub.get("published"):
                            counts["published"] += 1
                        else:
                            errors.append({"unit": unit["unit_id"],
                                           "publish": pub.get("reason")})
            except Exception as exc:  # noqa: BLE001
                counts["failed"] += 1
                errors.append({"unit": q.get("number"),
                               "error": f"{type(exc).__name__}: {exc}"})
        for u in gated_composite:
            try:
                with session.begin_nested():
                    unit, mapping, ctx = C.build_composite_unit(
                        u, lines, source,
                        run_id=str(__import__("uuid").uuid4()),
                        manifest_sha=index["manifest_sha256"],
                        md_sha=index["md_sha256"],
                    )
                    res = C.admit_unit(repo, mapping, ctx)
                    persist = res.get("persist", {})
                    qid = persist.get("question_id") or res.get("question_id")
                    if persist.get("persist") == "skipped_duplicate":
                        counts["duplicate"] += 1
                    elif res.get("admitted") and qid:
                        counts["admitted"] += 1
                    else:
                        counts["failed"] += 1
                        errors.append({"unit": unit["unit_id"], "reason": res.get("reason")})
                        continue
                    if qid and publish:
                        pub = C.publish_question(repo, qid, acted_by="exam-import")
                        if pub.get("published"):
                            counts["published"] += 1
                        else:
                            errors.append({"unit": unit["unit_id"],
                                           "publish": pub.get("reason")})
            except Exception as exc:  # noqa: BLE001
                counts["failed"] += 1
                errors.append({"unit": u.get("unit_id"),
                               "error": f"{type(exc).__name__}: {exc}"})
    rec = {"exam_id": eid, "admitted": counts["admitted"],
           "published": counts["published"], "failed": counts["failed"],
           "duplicate": counts["duplicate"], "errors": errors[:20]}
    result_path.write_text(json.dumps(rec, ensure_ascii=False, indent=2),
                           encoding="utf-8")
    return rec


def phase_admit(workers: int, db_url: str, limit: int | None, fmt: str | None = None,
                pdf_kind: str | None = None, publish: bool = False) -> None:
    paths = sorted(ART.glob("*/index.json"))
    paths = [str(p) for p in paths if json.loads(p.read_text(encoding="utf-8")).get("ready")]
    if fmt:
        paths = [
            p for p in paths
            if json.loads(Path(p).read_text(encoding="utf-8")).get("source_format") == fmt
        ]
    if pdf_kind:
        paths = [
            p for p in paths
            if json.loads(Path(p).read_text(encoding="utf-8")).get("pdf_kind") == pdf_kind
        ]
    if limit:
        paths = paths[:limit]
    print(f"admit exams: {len(paths)}", flush=True)
    done = 0
    total = Counter()
    with ProcessPoolExecutor(max_workers=workers,
                             initializer=_init_worker, initargs=(db_url,)) as pool:
        futs = [pool.submit(admit_one, p, db_url, publish) for p in paths]
        for fut in as_completed(futs):
            rec = fut.result()
            done += 1
            for k in ("admitted", "published", "failed", "duplicate"):
                total[k] += rec.get(k, 0)
            if done % 20 == 0:
                print(f"admit {done}/{len(paths)} {dict(total)}", flush=True)
    print(f"admit done {done} {dict(total)}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["parse", "parse-pdf", "parse-doc", "parse-image", "admit"], required=True)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--db-url", default=os.environ.get("QCORE_DATABASE_URL", ""))
    ap.add_argument("--format", choices=["docx", "pdf", "doc"], default=None)
    ap.add_argument("--pdf-kind", choices=["text", "mixed", "scanned"], default=None)
    ap.add_argument("--publish", action="store_true",
                    help="explicitly promote admitted revisions (default: hold, no auto-publication)")
    ap.add_argument("--kinds", default="text",
                    help="comma-separated PDF kinds for parse-pdf")
    args = ap.parse_args()
    if args.phase == "parse":
        phase_parse(args.workers, args.limit, _list_docx())
    elif args.phase == "parse-pdf":
        phase_parse(args.workers, args.limit,
                    _list_pdf_only(tuple(k.strip() for k in args.kinds.split(",") if k.strip())))
    elif args.phase == "parse-doc":
        phase_parse(args.workers, args.limit, _list_docs())
    elif args.phase == "parse-image":
        phase_parse(args.workers, args.limit, _list_images())
    else:
        if not args.db_url:
            raise SystemExit("--db-url or QCORE_DATABASE_URL is required")
        phase_admit(args.workers, args.db_url, args.limit, args.format, args.pdf_kind, args.publish)
    return 0


if __name__ == "__main__":
    sys.exit(main())
