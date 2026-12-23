# -*- coding: utf-8 -*-
"""Single-worker streaming pipeline: PDF-only -> OCR -> Reslice -> Manifest -> Admission.

No concurrency.  OCR uses the existing Preprocessing OCR client directly (no
proxy).  Reslice uses the existing reslice_pipeline.py and the MIMO key from
the first section of data/.llm_config.  Admission uses the existing
strict_adapter.generic_executor.  State is persisted as JSONL so a restart
resumes from the last finished paper.

Usage:
    python pdf_only_pipeline.py [--target-db qcore_six_subject_accept_01]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(r"D:\Project\AITutors")
SRC = ROOT / "Preprocessing" / "original" / "高一"
RUN = ROOT / "Question Core" / "runs" / "grade10_exam_import_01"
ART = RUN / "artifacts" / "exams"
OCR_ROOT = RUN / "ocr_pdf_only"
RESLICE_ROOT = RUN / "pdf_reslice"
PKG_ROOT = RUN / "pdf_packages"
STATE = RUN / "pdf_only_pipeline_status.jsonl"
HEARTBEAT = RUN / "pdf_only_pipeline_heartbeat.json"
LOG = RUN / "pdf_only_pipeline.log"
PY = sys.executable
sys.path.insert(0, str(ROOT / "Preprocessing" / "ocr_service"))
sys.path.insert(0, str(ROOT / "Preprocessing" / "exam_import"))
sys.path.insert(0, str(ROOT / "Preprocessing" / "scripts"))

import batch_convert_pdf as OCR  # noqa: E402


def log(msg: str) -> None:
    line = f"[{time.strftime('%F %T')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_state() -> dict[str, str]:
    done = {}
    if STATE.exists():
        for line in STATE.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if row.get("status") in ("imported", "gate_failed", "ocr_failed"):
                done[row["exam_id"]] = row["status"]
    return done


def llm_env() -> dict[str, str]:
    cfg = (ROOT / "Preprocessing" / "data" / ".llm_config").read_text(
        encoding="utf-8-sig", errors="replace"
    ).splitlines()
    vals = {}
    for line in cfg:
        if "=" in line:
            k, v = line.split("=", 1)
            vals.setdefault(k.strip(), v.strip())
    env = os.environ.copy()
    env["LLM_PROVIDER"] = "mimo"
    env["MIMO_API_KEY"] = vals.get("api_key", "")
    env["MIMO_BASE_URL"] = vals.get("base_url", "https://api.xiaomimimo.com/v1")
    env["MIMO_MODEL"] = vals.get("model", "mimo-v2.6-pro")
    env["RESLICE_LOCK_DIR"] = str(RUN / "reslice_locks")
    env["RESLICE_LOG_DIR"] = str(RUN / "reslice_logs")
    env["RESLICE_DATA_DIR"] = str(RUN / "reslice_data")
    env["RESLICE_DEBUG_DIR"] = str(RUN / "reslice_debug")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def papers() -> list[dict]:
    out = []
    index = {}
    for p in ART.glob("*/index.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if d.get("rel_path"):
            index[d["rel_path"]] = d
    for p in sorted(SRC.rglob("*.pdf")):
        if p.with_suffix(".docx").exists():
            continue
        rel = p.relative_to(SRC).as_posix()
        d = index.get(rel) or {}
        exam_id = d.get("exam_id") or f"pdf-{p.stem}"
        out.append({"pdf": p, "rel": rel, "exam_id": exam_id,
                    "subject": d.get("subject") or p.parent.name})
    return out


def ensure_ocr(paper: dict) -> Path | None:
    md = OCR_ROOT / paper["subject"] / f"{paper['pdf'].stem}.md"
    if md.exists() and md.stat().st_size > 100:
        return md
    outdir = OCR_ROOT / paper["subject"]
    outdir.mkdir(parents=True, exist_ok=True)
    OCR.session.proxies = {}
    OCR.session.verify = False
    OCR.TOKEN = (
        os.environ.get("OCR_API_TOKEN")
        or subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "[Environment]::GetEnvironmentVariable('OCR_API_TOKEN','User')"],
            text=True,
        ).strip()
    )
    OCR.LOG_FILE = str(RUN / "ocr_batch_internal.log")
    for attempt in range(1, 4):
        try:
            good, pages = OCR.process_pdf(
                str(paper["pdf"]), str(outdir), paper["pdf"].name, {}
            )
        except Exception as exc:  # noqa: BLE001
            good, pages = False, 0
            log(f"OCR EXC {paper['exam_id']} {type(exc).__name__}: {exc}")
        if good and md.exists():
            return md
        delay = 10 * (2 ** (attempt - 1))
        log(f"OCR RETRY {paper['exam_id']} attempt={attempt} pages={pages} sleep={delay}")
        time.sleep(delay)
    return None


def ensure_reslice(paper: dict, md: Path) -> tuple[Path | None, str]:
    out = RESLICE_ROOT / paper["exam_id"]
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / f"{md.stem}.manifest.json"
    if manifest.exists():
        try:
            d = json.loads(manifest.read_text(encoding="utf-8"))
            verdict = ((d.get("annotation_meta") or {})
                       .get("json_struct_verification") or {}).get("verdict")
            if verdict == "PASS":
                return manifest, "existing"
        except Exception:
            pass
    env = llm_env()
    cmd = [PY, str(ROOT / "Preprocessing" / "scripts" / "reslice_pipeline.py"),
           "--file", str(md), "--out", str(out)]
    try:
        r = subprocess.run(cmd, env=env, text=True, encoding="utf-8",
                           errors="replace", capture_output=True, timeout=7200)
    except subprocess.TimeoutExpired:
        return None, "reslice_timeout"
    if manifest.exists():
        try:
            d = json.loads(manifest.read_text(encoding="utf-8"))
            verdict = ((d.get("annotation_meta") or {})
                       .get("json_struct_verification") or {}).get("verdict")
            if verdict == "PASS":
                return manifest, "ok"
        except Exception:
            pass
    tail = (r.stdout or "")[-800:] + (r.stderr or "")[-800:]
    return None, f"gate_fail/rc={r.returncode}: {tail[-500:]}"


def ensure_package_and_import(paper: dict, md: Path, manifest: Path,
                              target_db: str) -> tuple[bool, str]:
    pkg = PKG_ROOT / paper["exam_id"]
    pkg.mkdir(parents=True, exist_ok=True)
    for src, name in ((md, "source.md"), (paper["pdf"], "source.pdf")):
        dst = pkg / name
        if not dst.exists():
            shutil.copyfile(src, dst)
    # Keep both the OCR image refs and reslice artifact paths available.
    for src_root, dst_name in ((md.parent / "imgs", "imgs"),
                               (manifest.parent / "_imgs", "_imgs")):
        if src_root.exists():
            dst = pkg / dst_name
            dst.mkdir(parents=True, exist_ok=True)
            for f in src_root.iterdir():
                if f.is_file() and not (dst / f.name).exists():
                    shutil.copyfile(f, dst / f.name)
    man = pkg / "manifest.json"
    shutil.copyfile(manifest, man)
    (pkg / "paper.json").write_text(json.dumps({
        "paper_id": paper["exam_id"],
        "subject": paper["subject"],
        "manifest_path": "manifest.json",
        "source_md_path": "source.md",
        "source_pdf_path": "source.pdf",
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    outdir = RUN / "pdf_pipeline_exec" / paper["exam_id"]
    outdir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "Question Core")
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [PY, "-m", "strict_adapter.generic_executor",
           "--paper", str(pkg / "paper.json"),
           "--target-db", target_db,
           "--out-dir", str(outdir)]
    try:
        r = subprocess.run(cmd, env=env, text=True, encoding="utf-8",
                           errors="replace", capture_output=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return False, "executor_timeout"
    summary = outdir / "run_summary.json"
    if summary.exists():
        try:
            totals = json.loads(summary.read_text(encoding="utf-8")).get("totals", {})
            if totals.get("persist_committed", 0) or totals.get("persist_revision_added", 0):
                return True, json.dumps(totals, ensure_ascii=False)
            if totals.get("admitted", 0):
                return True, json.dumps(totals, ensure_ascii=False)
        except Exception:
            pass
    return False, f"executor_rc={r.returncode}: {(r.stdout or '')[-400:]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target-db", default="qcore_six_subject_accept_01")
    args = ap.parse_args()
    RUN.mkdir(parents=True, exist_ok=True)
    done = load_state()
    todo = [p for p in papers() if p["exam_id"] not in done]
    consecutive_ocr_fail = 0
    log(f"start pdf-only pipeline total={len(todo)} target={args.target_db}")
    for i, paper in enumerate(todo, 1):
        HEARTBEAT.write_text(json.dumps({
            "updated": time.strftime("%F %T"), "index": i,
            "total": len(todo), "exam_id": paper["exam_id"],
            "stage": "ocr",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        md = ensure_ocr(paper)
        if not md:
            consecutive_ocr_fail += 1
            row = {"exam_id": paper["exam_id"], "status": "ocr_failed",
                   "at": time.strftime("%F %T")}
            with STATE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            log(f"OCR_FAILED {paper['exam_id']} consecutive={consecutive_ocr_fail}")
            if consecutive_ocr_fail >= 3:
                alert = {
                    "at": time.strftime("%F %T"),
                    "reason": "3 consecutive OCR failures (network/API), pipeline stopped",
                    "last_exam_id": paper["exam_id"],
                }
                (RUN / "pdf_only_pipeline_ALERT.json").write_text(
                    json.dumps(alert, ensure_ascii=False, indent=2), encoding="utf-8")
                log("ALERT " + alert["reason"])
                return 2
            continue
        consecutive_ocr_fail = 0
        HEARTBEAT.write_text(json.dumps({
            "updated": time.strftime("%F %T"), "index": i, "total": len(todo),
            "exam_id": paper["exam_id"], "stage": "reslice",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        manifest, reason = ensure_reslice(paper, md)
        if not manifest:
            row = {"exam_id": paper["exam_id"], "status": "gate_failed",
                   "reason": reason, "at": time.strftime("%F %T")}
            with STATE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            log(f"GATE_FAILED {paper['exam_id']} {reason[:200]}")
            continue
        HEARTBEAT.write_text(json.dumps({
            "updated": time.strftime("%F %T"), "index": i, "total": len(todo),
            "exam_id": paper["exam_id"], "stage": "admission",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        ok, info = ensure_package_and_import(paper, md, manifest, args.target_db)
        row = {"exam_id": paper["exam_id"],
               "status": "imported" if ok else "import_failed",
               "info": info, "at": time.strftime("%F %T")}
        with STATE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        log(f"{'IMPORTED' if ok else 'IMPORT_FAILED'} {paper['exam_id']} {info[:200]}")
        time.sleep(1)
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
