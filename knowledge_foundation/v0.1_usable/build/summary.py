# -*- coding: utf-8 -*-
"""Aggregate v0.1_usable statistics for the delivery report."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def main():
    s = {"subjects": {}, "totals": Counter(), "tiers": Counter(), "content_levels": Counter(),
         "relation_levels": Counter(), "relation_types": Counter(), "audit": Counter(), "quarantine_reasons": Counter()}
    for f, subj in SUBJECTS:
        nodes = load(OUT / "knowledge_nodes" / f"{f}.jsonl")
        contents = load(OUT / "knowledge_contents" / f"{f}.jsonl")
        rels = load(OUT / "knowledge_relations" / f"{f}.jsonl")
        q = load(OUT / "quarantine" / f"{f}.jsonl")
        audit = load(OUT / "audit" / f"{f}.jsonl")
        for c in contents:
            s["tiers"][c.get("consumer_tier")] += 1
            s["content_levels"][c.get("evidence_level")] += 1
        for r in rels:
            s["relation_levels"][r.get("evidence_level")] += 1
            s["relation_types"][r.get("relation_type")] += 1
        for a in audit:
            s["audit"][a.get("action")] += 1
        for x in q:
            for r in x.get("quarantine_reason") or []:
                s["quarantine_reasons"][r] += 1
        s["subjects"][subj] = {"nodes": len(nodes), "contents": len(contents), "relations": len(rels),
                                "scope": sum(1 for n in nodes if (n.get("scope") or "").strip()),
                                "aliases": sum(1 for n in nodes if n.get("aliases")),
                                "merged": sum(1 for n in nodes if n.get("merged_from")),
                                "split_candidates": sum(1 for n in nodes if "split_candidate" in (n.get("quality_flags") or [])),
                                "quarantined": len(q)}
        s["totals"]["nodes"] += len(nodes); s["totals"]["contents"] += len(contents); s["totals"]["relations"] += len(rels)
        s["totals"]["quarantined"] += len(q)
    s["totals"] = dict(s["totals"])
    (OUT / "quality").mkdir(parents=True, exist_ok=True)
    (OUT / "quality" / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: s[k] for k in ("totals", "tiers", "content_levels", "relation_levels", "relation_types", "audit")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
