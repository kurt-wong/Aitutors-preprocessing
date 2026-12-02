# -*- coding: utf-8 -*-
"""Closure tests: curriculum delivery, structure binding, relation evidence, stats reconciliation."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
FIN = KF / "v0.1_final" / "subjects"
OCR = KF / "01_ocr"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
OCR_NAME = {"chemistry": "化学", "history": "历史", "geography": "地理", "politics": "政治",
            "mathematics": "数学", "physics": "物理", "biology": "生物", "english": "英语", "chinese": "语文"}
WS = re.compile(r"[\s\u3000]+")


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def strict(s):
    return WS.sub("", s or "")


def pages(subj):
    text = (OCR / subj / "merged.md").read_text(encoding="utf-8")
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"<!-- page (\d+) -->", line.strip())
        if m:
            cur = int(m.group(1)); out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: strict("\n".join(v)) for k, v in out.items()}


def main():
    results = []

    def check(name, ok, detail=""):
        results.append({"test": name, "pass": bool(ok), "detail": detail})

    # 1 curriculum files & hashes
    files = sorted((OUT / "curriculum_structure").glob("*.json"))
    check("curriculum_files", len(files) == 9, f"{len(files)} files")
    for f in files:
        folder = f.stem
        src = FIN / folder / "curriculum_structure.json"
        check(f"curriculum_hash/{folder}", src.exists() and sha(src) == sha(f), "identical to V0.1-F")

    # 2 structure load / traversal / node binding
    total_nodes = 0
    unbound = 0
    name_mismatch = 0
    for folder, subject in SUBJECTS:
        struct = json.loads((OUT / "curriculum_structure" / f"{folder}.json").read_text(encoding="utf-8"))
        chapters = [r for r in struct if r.get("structure_type") == "chapter"]
        check(f"structure_load/{folder}", len(struct) > 0 and len(chapters) > 0, f"rows={len(struct)} chapters={len(chapters)}")
        byid = {r["structure_id"]: r for r in struct}
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        total_nodes += len(nodes)
        for n in nodes:
            sid = n.get("structure_id")
            if sid not in byid:
                unbound += 1
            elif byid[sid].get("name") != n.get("chapter_name"):
                name_mismatch += 1
    check("all_nodes_bound_to_chapter", unbound == 0, f"unbound={unbound} of {total_nodes}")
    check("chapter_name_consistent", name_mismatch == 0, f"mismatch={name_mismatch}")

    # 3 math/physics source_evidence strict page hit
    for folder, subject in (("mathematics", "数学"), ("physics", "物理")):
        ps = pages(subject)
        rels = load(OUT / "knowledge_relations" / f"{folder}.jsonl")
        se = [r for r in rels if r.get("evidence_level") == "source_evidence"]
        bad = []
        for r in se:
            ev = (r.get("evidence_refs") or [{}])[0]
            page, quote = ev.get("page"), ev.get("evidence_quote") or ""
            if not page or not quote or strict(quote) not in ps.get(page, ""):
                bad.append(r["relation_id"])
        check(f"source_evidence_strict/{folder}", not bad, f"source={len(se)} bad={len(bad)}")

    # 4 disposition ledger completeness
    total_orig = 0
    missing = 0
    for folder in ("mathematics", "physics"):
        rows = load(OUT / "quality" / f"relation_dispositions_{folder}.jsonl")
        total_orig += len(rows)
        missing += sum(1 for r in rows if r.get("status") == "MISSING")
    check("dispositions_705", total_orig == 705 and missing == 0, f"rows={total_orig} missing={missing}")

    # 5 relation policy
    bad_prereq = 0
    bad_derived = 0
    for folder, _ in SUBJECTS:
        for r in load(OUT / "knowledge_relations" / f"{folder}.jsonl"):
            if r.get("relation_type") == "prerequisite" and r.get("evidence_level") != "source_evidence":
                bad_prereq += 1
            if r.get("evidence_level") == "semantic_derived" and (not (r.get("reasoning_summary") or "").strip() or r.get("consumer_use") == ["path"]):
                bad_derived += 1
    check("prerequisite_evidence_policy", bad_prereq == 0, f"violations={bad_prereq}")
    check("derived_consumption_policy", bad_derived == 0, f"violations={bad_derived}")

    # 6 auxiliary/weak and domain reconciliation
    weak = load(OUT / "auxiliary" / "weak_relations.jsonl")
    check("weak_relations_808", len(weak) == 808 and len({r["relation_id"] for r in weak}) == 808, f"rows={len(weak)}")
    rec = json.loads((OUT / "quality" / "reconciliation.json").read_text(encoding="utf-8"))
    check("domain_unique_1120", rec["domain_nodes"]["unique"] == 1120, str(rec["domain_nodes"]["unique"]))
    check("domain_memberships_1121", rec["domain_nodes"]["memberships"] == 1121, str(rec["domain_nodes"]["memberships"]))

    # 7 quarantine isolation
    for folder, _ in SUBJECTS:
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        q = load(OUT / "quarantine" / f"{folder}.jsonl")
        ids = {n["node_id"] for n in nodes}
        qids = {x.get("node_id") for x in q if x.get("entity_type") == "knowledge_node"}
        check(f"quarantine_isolation/{folder}", not (ids & qids), f"overlap={len(ids & qids)}")

    passed = sum(1 for r in results if r["pass"])
    report = {"total": len(results), "passed": passed, "failed": len(results) - passed,
              "pass_rate": round(100 * passed / len(results), 1), "results": results}
    (OUT / "quality" / "closure_tests.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("total", "passed", "failed", "pass_rate")}, ensure_ascii=False))
    for r in results:
        if not r["pass"]:
            print("FAIL", r["test"], r["detail"])


if __name__ == "__main__":
    main()
