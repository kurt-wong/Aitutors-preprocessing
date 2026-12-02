# -*- coding: utf-8 -*-
"""Build the disposition ledger for all original math/physics source_evidence relations."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
SUBJECTS = {"mathematics": "数学", "physics": "物理"}


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def main():
    summary = {}
    for folder, subject in SUBJECTS.items():
        original = load(OUT / "work" / "closure" / f"original_{folder}_relations.jsonl")
        final = {r["relation_id"]: r for r in load(OUT / "knowledge_relations" / f"{folder}.jsonl")}
        aux = {r["relation_id"]: r for r in load(OUT / "auxiliary" / f"rejected_relations_{folder}.jsonl")}
        orig_se = [r for r in original if r.get("evidence_level") == "source_evidence"]
        rows = []
        c = Counter()
        for o in orig_se:
            rid = o["relation_id"]
            f = final.get(rid)
            a = aux.get(rid)
            old_page = (o.get("evidence_refs") or [{}])[0].get("page")
            old_quote = (o.get("evidence_refs") or [{}])[0].get("evidence_quote") or ""
            if f and f.get("evidence_level") == "source_evidence":
                new_page = (f.get("evidence_refs") or [{}])[0].get("page")
                new_quote = (f.get("evidence_refs") or [{}])[0].get("evidence_quote") or ""
                if new_page != old_page:
                    st = "source_evidence_repage"
                elif new_quote != old_quote:
                    st = "source_evidence_reanchor"
                else:
                    st = "source_evidence_kept"
                row = {"relation_id": rid, "subject": subject, "status": st,
                       "old_page": old_page, "new_page": new_page, "new_quote": new_quote[:300]}
            elif f and f.get("evidence_level") == "semantic_derived":
                st = "semantic_derived"
                row = {"relation_id": rid, "subject": subject, "status": st,
                       "old_page": old_page, "reasoning_summary": (f.get("reasoning_summary") or "")[:300]}
            elif a is not None:
                st = a.get("closure_status") or "auxiliary"
                row = {"relation_id": rid, "subject": subject, "status": st,
                       "old_page": old_page, "reason": (a.get("closure_reason") or "")[:300]}
            else:
                st = "MISSING"
                row = {"relation_id": rid, "subject": subject, "status": st, "old_page": old_page}
            c[st] += 1
            rows.append(row)
        write(OUT / "quality" / f"relation_dispositions_{folder}.jsonl", rows)
        summary[subject] = {"original_source_evidence": len(orig_se), "counts": dict(c),
                            "final_formal": len(final), "aux": len(aux)}
        print(subject, summary[subject], flush=True)
    (OUT / "quality" / "relation_dispositions_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
