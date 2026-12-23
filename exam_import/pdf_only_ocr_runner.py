# -*- coding: utf-8 -*-
"""OCR PDF-only original exams with the existing Preprocessing OCR pipeline.

Runs in the background; outputs raw OCR Markdown under
Preprocessing/Ocr-markdown/grade10-pdf-only/<subject>/.
Reslice/Manifest/Admission is a separate stage after OCR completes.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\Project\AITutors")
SRC = ROOT / "Preprocessing" / "original" / "高一"
OUT = ROOT / "Question Core" / "runs" / "grade10_exam_import_01" / "ocr_pdf_only"
LOG = ROOT / "Question Core" / "runs" / "grade10_exam_import_01" / "pdf_only_ocr.log"
sys.path.insert(0, str(ROOT / "Preprocessing" / "ocr_service"))
os.environ["OCR_API_TOKEN"] = (
    os.environ.get("OCR_API_TOKEN")
    or __import__("subprocess").check_output(
        ["powershell", "-NoProfile", "-Command",
         "[Environment]::GetEnvironmentVariable('OCR_API_TOKEN','User')"],
        text=True).strip()
)

import batch_convert_pdf as B  # noqa: E402
B.session.proxies = {}
B.session.verify = False
B.TOKEN = os.environ["OCR_API_TOKEN"]
B.LOG_FILE = str(LOG.parent / "ocr_batch_internal.log")


def main() -> int:
    pdfs = []
    for p in sorted(SRC.rglob("*.pdf")):
        if p.with_suffix(".docx").exists():
            continue
        subject = p.parent.name
        outdir = OUT / subject
        md = outdir / f"{p.stem}.md"
        if md.exists() and md.stat().st_size > 100:
            continue
        pdfs.append((p, outdir))
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"[{time.strftime('%F %T')}] start pdf_only_ocr pending={len(pdfs)}\n")
    ok = fail = 0
    for i, (pdf, outdir) in enumerate(pdfs, 1):
        try:
            outdir.mkdir(parents=True, exist_ok=True)
            good, pages = B.process_pdf(str(pdf), str(outdir), pdf.name, {})
        except Exception as exc:  # noqa: BLE001
            good, pages = False, 0
            with LOG.open("a", encoding="utf-8") as log:
                log.write(f"[{time.strftime('%F %T')}] ERR {pdf} {type(exc).__name__}: {exc}\n")
        if good:
            ok += 1
        else:
            fail += 1
        with LOG.open("a", encoding="utf-8") as log:
            log.write(f"[{time.strftime('%F %T')}] {i}/{len(pdfs)} "
                      f"{'OK' if good else 'FAIL'} pages={pages} {pdf.name}\n")
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"[{time.strftime('%F %T')}] done ok={ok} fail={fail}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
