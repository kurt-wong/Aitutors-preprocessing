# -*- coding: utf-8 -*-
"""Reconcile weak_relations count and domain-node coverage against actual files."""
import json
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


weak = load(OUT / "auxiliary" / "weak_relations.jsonl")
weak_ids = [x.get("relation_id") for x in weak]
print("weak rows", len(weak), "distinct ids", len(set(weak_ids)), "duplicates", len(weak) - len(set(weak_ids)))

total_nodes = 0
memberships = 0
union = set()
invalid = 0
dups = 0
per = {}
for f, s in SUBJECTS:
    nodes = load(OUT / "knowledge_nodes" / f"{f}.jsonl")
    ids = {n["node_id"] for n in nodes}
    total_nodes += len(nodes)
    mapd = json.loads((OUT / "quality" / f"{f}_map.json").read_text(encoding="utf-8"))
    seen = set()
    sub_members = 0
    for d in mapd.get("domains") or []:
        for nid in d.get("node_ids") or []:
            sub_members += 1
            if nid not in ids:
                invalid += 1
            if nid in seen:
                dups += 1
            seen.add(nid)
    memberships += sub_members
    union |= seen
    per[s] = {"domains": len(mapd.get("domains") or []), "memberships": sub_members, "unique": len(seen)}
print("domain memberships", memberships, "unique union", len(union), "invalid", invalid, "intra-subject duplicates", dups)
print("coverage unique/total", round(100 * len(union) / total_nodes, 1))
print(json.dumps(per, ensure_ascii=False))
(OUT / "quality").mkdir(parents=True, exist_ok=True)
(OUT / "quality" / "reconciliation.json").write_text(json.dumps({
    "weak_relations": {"rows": len(weak), "distinct_ids": len(set(weak_ids)), "duplicates": len(weak) - len(set(weak_ids))},
    "domain_nodes": {"total_nodes": total_nodes, "memberships": memberships, "unique": len(union),
                     "invalid": invalid, "intra_subject_duplicates": dups,
                     "coverage_pct": round(100 * len(union) / total_nodes, 1), "per_subject": per},
}, ensure_ascii=False, indent=2), encoding="utf-8")
