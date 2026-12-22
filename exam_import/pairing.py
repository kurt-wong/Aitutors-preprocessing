# -*- coding: utf-8 -*-
"""Exam source identity and dual-format pairing over the inventory.

Identity here is deliberately conservative and explicit:

* a *group* is (year, exam-type, subject, normalised file stem);
* within a group, DOC/DOCX/PDF are paired by that same normalised stem;
* the identity is the group, not the file; every file keeps its own
  ``source_file_id`` (its relative path) and SHA-256.

This is a filename+directory level pairing pass.  Content-level confirmation
(page count / question count / text similarity) is recorded only where the
parser produced it; the pairing report states which evidence is present.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

PAREN = re.compile(r"[（(]\s*\d+\s*[)）]")
NOISE = re.compile(
    r"(教师版|含答案|答案版|解析版|原卷版|学生版|word版|pdf版|精编版|详解版|解析|答案)"
)
PUNCT = re.compile(r"[\s_\-—·,，.。]+")


def norm_stem(name: str) -> str:
    s = Path(name).stem
    s = PAREN.sub("", s)
    s = NOISE.sub("", s)
    s = s.replace("（", "(").replace("）", ")")
    return PUNCT.sub("", s)


def group_key(rel: str) -> tuple[str, str, str, str] | None:
    parts = rel.split("/")
    if len(parts) < 4:
        return None
    return (parts[0], parts[1], parts[2], norm_stem(parts[-1]))


def source_file_id(rel: str) -> str:
    return "sf-" + hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]


def exam_source_id(key: tuple[str, str, str, str]) -> str:
    return "ex-" + hashlib.sha1("|".join(key).encode("utf-8")).hexdigest()[:16]



def _duplicate_sha_groups(rows):
    """Report same-SHA file groups; does not mutate pairing groups."""
    by_sha = defaultdict(list)
    for rel, _ext, _size, sha, *_rest in rows:
        if sha:
            by_sha[sha].append(rel)
    return [{"sha256": sha, "rel_paths": paths}
            for sha, paths in by_sha.items() if len(paths) > 1]


def _dedupe_same_sha_rows(rows):
    """Keep the first row per SHA; retain dropped rows for audit."""
    seen = {}
    kept = []
    dropped = []
    for row in rows:
        sha = row[3]
        rel = row[0]
        if sha and sha in seen:
            dropped.append({"sha256": sha, "kept": seen[sha], "dropped": rel})
        else:
            if sha:
                seen[sha] = rel
            kept.append(row)
    return kept, dropped

def build(inv_path: str | Path, out_dir: str | Path, dedupe_same_sha: bool = True) -> dict:
    con = sqlite3.connect(str(inv_path))
    rows = con.execute(
        "select rel_path, ext, size, sha256, path_year, path_exam_type, "
        "path_subject, path_semester, pdf_kind, pages from files"
    ).fetchall()
    dropped_duplicates = []
    if dedupe_same_sha:
        rows, dropped_duplicates = _dedupe_same_sha_rows(rows)
    groups: dict[tuple, dict] = {}
    for (rel, ext, size, sha, year, etype, subject, semester, pdf_kind, pages) in rows:
        key = group_key(rel)
        if key is None:
            continue
        g = groups.setdefault(key, {"files": [], "sha": set()})
        g["files"].append({
            "source_file_id": source_file_id(rel),
            "rel_path": rel, "ext": ext.lstrip("."), "size": size,
            "sha256": sha, "pdf_kind": pdf_kind, "pages": pages,
        })
        g["sha"].add(sha)

    groups_out = []
    kind_counter: Counter = Counter()
    subject_counter: Counter = Counter()
    semester_counter: Counter = Counter()
    status_counter: Counter = Counter()
    for key, g in groups.items():
        exts = sorted({f["ext"] for f in g["files"]})
        fmts = set(exts)
        if "docx" in fmts and "pdf" in fmts:
            category = "MATCHED_EXACT" if len(g["files"]) == 2 else "MATCHED_EQUIVALENT"
        elif "doc" in fmts and "pdf" in fmts:
            category = "MATCHED_EQUIVALENT"
        elif "doc" in fmts and "docx" in fmts and "pdf" in fmts:
            category = "MATCHED_EQUIVALENT"
        elif fmts == {"pdf"}:
            category = "PDF_ONLY"
        elif fmts <= {"docx"}:
            category = "DOCX_ONLY"
        elif fmts <= {"doc"}:
            category = "DOC_ONLY"
        elif fmts == {"doc", "docx"}:
            category = "MATCHED_EQUIVALENT"
        else:
            category = "AMBIGUOUS"
        # version variant: more than one file per format in the same group
        per_fmt = Counter(f["ext"] for f in g["files"])
        variant = any(v > 1 for v in per_fmt.values())
        status = category
        if variant and category.startswith("MATCHED"):
            status = "MATCHED_VERSION_VARIANT"
        groups_out.append({
            "exam_source_id": exam_source_id(key),
            "group_key": list(key),
            "year": key[0], "exam_type": key[1], "subject": key[2],
            "semester": "上" if "上" in key[1] else ("下" if "下" in key[1] else ""),
            "category": category, "status": status,
            "file_count": len(g["files"]),
            "formats": exts,
            "distinct_sha256": len(g["sha"]),
            "files": g["files"],
        })
        kind_counter[status] += 1
        subject_counter[key[2]] += 1
        semester_counter["上" if "上" in key[1] else ("下" if "下" in key[1] else "不明")] += 1

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pairing.jsonl").write_text(
        "\n".join(json.dumps(g, ensure_ascii=False) for g in groups_out) + "\n",
        encoding="utf-8",
    )
    summary = {
        "files": len(rows),
        "exam_groups": len(groups_out),
        "status_counts": dict(kind_counter),
        "subject_counts": dict(subject_counter),
        "semester_counts": dict(semester_counter),
        "exact_duplicate_files": sum(1 for r in rows if r[3] is None),
        "duplicate_sha_groups": _duplicate_sha_groups(rows),
        "dedupe_same_sha": bool(dedupe_same_sha),
        "duplicate_files_dropped": dropped_duplicates,
    }
    (out / "pairing_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def pdf_only_rows(inv_path: str | Path, kinds=("text",)) -> list[tuple[str, str, str, str]]:
    """PDFs whose group has no DOC/DOCX counterpart and whose text layer is usable."""
    con = sqlite3.connect(str(inv_path))
    rows = con.execute(
        "select rel_path, sha256, path_subject, pdf_kind from files where ext='.pdf'"
    ).fetchall()
    doc_keys = {
        group_key(r[0])
        for r in con.execute("select rel_path from files where ext in ('.doc','.docx')")
    }
    out = []
    for rel, sha, subject, kind in rows:
        key = group_key(rel)
        if key is None or key in doc_keys:
            continue
        if kind not in kinds:
            continue
        out.append((rel, sha, subject, "pdf"))
    return sorted(out)


if __name__ == "__main__":
    import sys

    print(json.dumps(build(sys.argv[1], sys.argv[2]), ensure_ascii=False, indent=2))
