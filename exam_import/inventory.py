# -*- coding: utf-8 -*-
"""Grade-10 teacher-version exam corpus inventory (read-only over sources).

Two phases (resumable and independently runnable):

  hash   : SHA-256 + size + real-format sniff for DOC/DOCX/PDF/JPG/JPEG/PNG
  probe  : PDF page/text classification and DOCX structure statistics

Outputs in ``--out``: ``inventory.sqlite3`` and ``inventory.jsonl``.

No source file is modified, moved or deleted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sqlite3
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

EXT_KIND = {
    ".doc": "doc", ".docx": "docx", ".pdf": "pdf",
    ".jpg": "image", ".jpeg": "image", ".png": "image",
}

logging.disable(logging.WARNING)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sniff_format(path: str) -> str:
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return "unreadable"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "ole"
    if head.startswith(b"{\\rtf"):
        return "rtf"
    return "other:" + head[:4].hex()


def hash_one(args: tuple[str, str]) -> dict:
    rel, src = args
    path = os.path.join(src, rel)
    ext = os.path.splitext(rel)[1].lower()
    rec: dict = {"rel_path": rel, "name": os.path.basename(rel), "ext": ext}
    try:
        rec["size"] = os.path.getsize(path)
        rec["sha256"] = sha256_file(path)
        rec["real_format"] = sniff_format(path)
        rec["ext_mismatch"] = not (
            (ext in (".doc", ".docx") and rec["real_format"] in ("zip", "ole"))
            or (ext == ".pdf" and rec["real_format"] == "pdf")
            or (ext in (".jpg", ".jpeg") and rec["real_format"] == "jpeg")
            or (ext == ".png" and rec["real_format"] == "png")
        )
    except Exception as exc:  # noqa: BLE001
        rec["error"] = f"{type(exc).__name__}: {exc}"
    return rec


def probe_pdf(path: str) -> dict:
    import pypdf

    info: dict = {}
    try:
        r = pypdf.PdfReader(path, strict=False)
        info["pages"] = len(r.pages)
        info["encrypted"] = bool(r.is_encrypted)
        n = min(3, len(r.pages))
        chars = []
        for i in range(n):
            try:
                chars.append(len((r.pages[i].extract_text() or "").strip()))
            except Exception:
                chars.append(0)
        info["chars_head"] = json.dumps(chars)
        if not chars:
            info["pdf_kind"] = "empty"
        elif all(c > 80 for c in chars):
            info["pdf_kind"] = "text"
        elif all(c <= 10 for c in chars):
            info["pdf_kind"] = "scanned"
        else:
            info["pdf_kind"] = "mixed"
        if len(r.pages) > n:
            try:
                info["chars_last"] = len((r.pages[-1].extract_text() or "").strip())
            except Exception:
                info["chars_last"] = None
    except Exception as exc:  # noqa: BLE001
        info["pdf_error"] = f"{type(exc).__name__}: {exc}"
    return info


def probe_docx(path: str) -> dict:
    info: dict = {}
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "word/document.xml" not in names:
                info["docx_error"] = "missing word/document.xml"
                return info
            data = z.read("word/document.xml")
            info["docx_paragraphs"] = data.count(b"<w:p ") + data.count(b"<w:p>")
            info["docx_tables"] = data.count(b"<w:tbl>")
            info["docx_media"] = sum(1 for x in names if x.startswith("word/media/"))
            info["docx_omml"] = data.count(b"<m:oMath")
            info["docx_drawings"] = data.count(b"<w:drawing")
            info["docx_body_bytes"] = len(data)
    except Exception as exc:  # noqa: BLE001
        info["docx_error"] = f"{type(exc).__name__}: {exc}"
    return info


def probe_doc(path: str) -> dict:
    return {"doc_bytes": os.path.getsize(path)}


def probe_one(args: tuple[str, str, str]) -> dict:
    rel, src, ext = args
    path = os.path.join(src, rel)
    rec: dict = {"rel_path": rel}
    try:
        if ext == ".pdf":
            rec.update(probe_pdf(path))
        elif ext == ".docx":
            rec.update(probe_docx(path))
        elif ext == ".doc":
            rec.update(probe_doc(path))
    except Exception as exc:  # noqa: BLE001
        rec["probe_error"] = f"{type(exc).__name__}: {exc}"
    return rec


def classify_path(rel: str) -> dict:
    parts = rel.split("/")
    exam_type = parts[1] if len(parts) > 1 else ""
    semester = ""
    if "(上)" in exam_type or "（上）" in exam_type:
        semester = "上"
    elif "(下)" in exam_type or "（下）" in exam_type:
        semester = "下"
    return {
        "path_year": parts[0] if parts else "",
        "path_exam_type": exam_type,
        "path_subject": parts[2] if len(parts) > 2 else "",
        "path_semester": semester,
    }


def make_schema(con: sqlite3.Connection) -> None:
    con.execute(
        """CREATE TABLE IF NOT EXISTS files (
            rel_path TEXT PRIMARY KEY, name TEXT, ext TEXT, size INTEGER,
            sha256 TEXT, real_format TEXT, ext_mismatch INTEGER,
            pages INTEGER, encrypted INTEGER, pdf_kind TEXT, chars_head TEXT,
            chars_last INTEGER, pdf_error TEXT, docx_paragraphs INTEGER,
            docx_tables INTEGER, docx_media INTEGER, docx_omml INTEGER,
            docx_drawings INTEGER, docx_body_bytes INTEGER, docx_error TEXT,
            doc_bytes INTEGER, error TEXT, probe_error TEXT,
            path_year TEXT, path_exam_type TEXT, path_subject TEXT,
            path_semester TEXT)"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_sha ON files(sha256)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_subject ON files(path_subject)")
    con.commit()


HASH_COLS = ["rel_path", "name", "ext", "size", "sha256", "real_format",
             "ext_mismatch", "error", "path_year", "path_exam_type",
             "path_subject", "path_semester"]

PROBE_COLS = ["rel_path", "pages", "encrypted", "pdf_kind", "chars_head",
              "chars_last", "pdf_error", "docx_paragraphs", "docx_tables",
              "docx_media", "docx_omml", "docx_drawings", "docx_body_bytes",
              "docx_error", "doc_bytes", "probe_error"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--phase", choices=["hash", "probe", "all"], default="all")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    db_path = out / "inventory.sqlite3"

    if args.phase in ("hash", "all"):
        if db_path.exists():
            db_path.unlink()
        files = sorted(
            p.relative_to(src).as_posix()
            for p in src.rglob("*")
            if p.is_file() and p.suffix.lower() in EXT_KIND
        )
        print(f"hash: files={len(files)}", flush=True)
        con = sqlite3.connect(db_path)
        make_schema(con)
        cols = ",".join(HASH_COLS)
        q = f"INSERT OR REPLACE INTO files ({cols}) VALUES ({','.join('?' * len(HASH_COLS))})"
        done = 0
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(hash_one, (rel, str(src))): rel for rel in files}
            for fut in as_completed(futs):
                rec = fut.result()
                rec.update(classify_path(rec["rel_path"]))
                con.execute(q, [rec.get(c) for c in HASH_COLS])
                done += 1
                if done % 500 == 0:
                    con.commit()
                    print(f"hash progress {done}/{len(files)}", flush=True)
        con.commit()
        con.close()
        print(f"hash done {done}", flush=True)

    if args.phase in ("probe", "all"):
        con = sqlite3.connect(db_path)
        con.execute("PRAGMA journal_mode=WAL")
        rows = con.execute("SELECT rel_path, ext FROM files").fetchall()
        todo = [(rel, str(src), ext) for rel, ext in rows if ext in (".pdf", ".docx", ".doc")]
        print(f"probe: files={len(todo)}", flush=True)
        done = 0
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            futs = {pool.submit(probe_one, item): item[0] for item in todo}
            for fut in as_completed(futs):
                rec = fut.result()
                sets = ", ".join(f"{c}=?" for c in PROBE_COLS[1:])
                con.execute(
                    f"UPDATE files SET {sets} WHERE rel_path=?",
                    [rec.get(c) for c in PROBE_COLS[1:]] + [rec["rel_path"]],
                )
                done += 1
                if done % 500 == 0:
                    con.commit()
                    print(f"probe progress {done}/{len(todo)}", flush=True)
        con.commit()
        con.close()
        print(f"probe done {done}", flush=True)

    return 0


if __name__ == "__main__":
    sys.exit(main())
