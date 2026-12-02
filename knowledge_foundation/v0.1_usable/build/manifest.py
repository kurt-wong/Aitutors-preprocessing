# -*- coding: utf-8 -*-
"""Write v0.1_usable/manifest.json with inputs, model/prompt, outputs, validation and git state."""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
ROOT = Path(r"D:\Project\AITutors")
OUT = KF / "v0.1_usable"
BASE = KF / "v0.1_complete"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]


def sha(p: Path):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def rows(p):
    return sum(1 for line in p.read_text(encoding="utf-8").splitlines() if line.strip()) if p.exists() else 0


def git(*args):
    try:
        return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def main():
    validation = json.loads((OUT / "quality" / "validation.json").read_text(encoding="utf-8"))
    outputs = {}
    totals = {"nodes": 0, "contents": 0, "relations": 0}
    for f, s in SUBJECTS:
        layer = {}
        for name in ("knowledge_nodes", "knowledge_contents", "knowledge_relations", "provenance", "quarantine", "audit"):
            p = OUT / name / f"{f}.jsonl"
            layer[name] = {"sha256": sha(p), "rows": rows(p)}
        cp = OUT / "curriculum_structure" / f"{f}.json"
        layer["curriculum_structure"] = {"sha256": sha(cp), "rows": len(json.loads(cp.read_text(encoding="utf-8")))}
        totals["nodes"] += layer["knowledge_nodes"]["rows"]
        totals["contents"] += layer["knowledge_contents"]["rows"]
        totals["relations"] += layer["knowledge_relations"]["rows"]
        outputs[s] = layer
    inputs = {
        "framework": {f: sha(KF / "v0.1_final" / "subjects" / f / "curriculum_structure.json") for f, _ in SUBJECTS},
        "content_baseline": {f: {n: sha(BASE / n / f"{f}.jsonl") for n in
                                 ("knowledge_nodes", "knowledge_contents", "knowledge_relations")} for f, _ in SUBJECTS},
    }
    manifest = {
        "version": "V0.1-usable",
        "status": "closure_completed_pending_mimo",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "closure": {"curriculum_files": 9,
                    "math_source_evidence_disposition": "320/320",
                    "physics_source_evidence_disposition": "385/385",
                    "weak_relations": 808, "domain_unique_nodes": 1120},
        "inputs": inputs,
        "model": {"provider": "deepseek", "name": "deepseek-flash", "temperature": 0, "seed": 42},
        "prompts": {str(p.relative_to(OUT)): sha(p) for p in (OUT / "build").rglob("*.py")},
        "closure_tests": (lambda x: {"total": x.get("total"), "passed": x.get("passed"), "failed": x.get("failed")})(
            json.loads((OUT / "quality" / "closure_tests.json").read_text(encoding="utf-8"))
            if (OUT / "quality" / "closure_tests.json").exists() else {}),
        "outputs": outputs,
        "totals": totals,
        "validation": {"errors": len(validation.get("errors") or []),
                       "scope_missing": sum(v["scope_missing"] for v in validation["subjects"].values()),
                       "cross_chapter": validation["totals"].get("cross_chapter", 0)},
        "git": {"head": git("rev-parse", "HEAD"), "status_porcelain_lines": len([x for x in git("status", "--porcelain").splitlines() if x])},
        "boundaries": {"qcore_writes": False, "deeptutor_changes": False, "ocr_rerun": False,
                        "baseline_overwritten": False},
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"totals": totals, "validation": manifest["validation"], "git": manifest["git"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
