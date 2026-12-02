# -*- coding: utf-8 -*-
"""Engineering + semantic-contract validation for v0.1_usable."""
from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
CT = {"definition", "property", "explanation", "formula", "derivation", "method", "process", "experiment",
      "example", "common_error", "extension", "condition", "application", "table", "figure", "other"}
RT = {"prerequisite", "part_of", "has_part", "is_a", "derives_from", "applies_to", "contrasts_with",
      "related_to", "depends_on", "explains", "equivalent_to", "causes"}


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def main():
    report = {"subjects": {}, "errors": [], "warnings": []}
    totals = Counter()
    node_all = set()
    for folder, subject in SUBJECTS:
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        contents = load(OUT / "knowledge_contents" / f"{folder}.jsonl")
        rels = load(OUT / "knowledge_relations" / f"{folder}.jsonl")
        prov = load(OUT / "provenance" / f"{folder}.jsonl")
        q = load(OUT / "quarantine" / f"{folder}.jsonl")
        ids = {n["node_id"] for n in nodes}
        node_all |= ids
        errs = []
        if len(nodes) != len(ids):
            errs.append(f"duplicate node ids {len(nodes)-len(ids)}")
        for n in nodes:
            for k in ("node_id", "subject", "canonical_name", "node_type", "description", "scope", "status", "confidence", "semantic_status", "object_kind"):
                if k not in n:
                    errs.append(f"node {n.get('node_id')} missing {k}")
            if n.get("object_kind") != "knowledge":
                errs.append(f"non-knowledge node in formal layer: {n.get('node_id')}")
            if not (n.get("description") or "").strip():
                errs.append(f"empty description: {n.get('node_id')}")
        for c in contents:
            for k in ("content_id", "subject", "content_type", "title", "body", "related_node_ids", "content_origin", "origin_verified", "evidence_level", "consumer_tier", "status", "confidence"):
                if k not in c:
                    errs.append(f"content {c.get('content_id')} missing {k}")
            if c.get("origin_verified") == "unverified" or c.get("evidence_level") == "unverified":
                errs.append(f"unverified content in formal layer: {c.get('content_id')}")
            if c.get("consumer_tier") not in ("fact", "explanation"):
                errs.append(f"bad consumer_tier: {c.get('content_id')}")
            if c.get("content_type") not in CT:
                errs.append(f"bad content_type: {c.get('content_id')}")
            if any(i not in ids for i in c.get("related_node_ids") or []):
                errs.append(f"content broken node ref: {c.get('content_id')}")
        for r in rels:
            for k in ("relation_id", "source_node_id", "target_node_id", "relation_type", "relation_scope", "evidence_level", "evidence_refs", "confidence", "status", "consumer_use"):
                if k not in r:
                    errs.append(f"relation {r.get('relation_id')} missing {k}")
            if r.get("source_node_id") not in ids or r.get("target_node_id") not in ids:
                errs.append(f"relation broken endpoint: {r.get('relation_id')}")
            if r.get("relation_type") not in RT:
                errs.append(f"bad relation_type: {r.get('relation_id')}")
            if r.get("relation_type") == "prerequisite" and r.get("evidence_level") != "source_evidence":
                errs.append(f"derived prerequisite: {r.get('relation_id')}")
            if r.get("evidence_level") == "semantic_derived" and not (r.get("reasoning_summary") or "").strip():
                errs.append(f"derived relation without rationale: {r.get('relation_id')}")
        # provenance coverage
        prov_ids = {(p.get("entity_type"), p.get("entity_id")) for p in prov}
        missing = [n["node_id"] for n in nodes if ("knowledge_node", n["node_id"]) not in prov_ids]
        missing += [c["content_id"] for c in contents if ("knowledge_content", c["content_id"]) not in prov_ids]
        if missing:
            errs.append(f"missing provenance: {len(missing)}")
        # quarantine overlap
        qids = {x.get("node_id") for x in q if x.get("entity_type") == "knowledge_node"}
        qids |= {x.get("content_id") for x in q if x.get("entity_type") == "knowledge_content"}
        if qids & (ids | {c["content_id"] for c in contents}):
            errs.append("quarantine overlaps formal layer")
        # stats
        scope = sum(1 for n in nodes if (n.get("scope") or "").strip())
        tiers = Counter(c.get("consumer_tier") for c in contents)
        levels = Counter(c.get("evidence_level") for c in contents)
        rel_levels = Counter(r.get("evidence_level") for r in rels)
        rel_types = Counter(r.get("relation_type") for r in rels)
        node_ch = {n["node_id"]: n.get("structure_id") for n in nodes}
        cross = sum(1 for r in rels if node_ch.get(r["source_node_id"]) != node_ch.get(r["target_node_id"]))
        sub = {"nodes": len(nodes), "contents": len(contents), "relations": len(rels),
               "scope": scope, "scope_missing": len(nodes) - scope,
               "aliases": sum(1 for n in nodes if n.get("aliases")),
               "tiers": dict(tiers), "content_levels": dict(levels), "relation_levels": dict(rel_levels),
               "relation_types": dict(rel_types), "cross_chapter": cross, "quarantined": len(q), "errors": errs}
        report["subjects"][subject] = sub
        for k in ("nodes", "contents", "relations", "quarantined"):
            totals[k] += sub[k]
        report["errors"].extend(f"{subject}: {e}" for e in errs)
    report["totals"] = dict(totals)
    report["totals"]["cross_chapter"] = sum(s["cross_chapter"] for s in report["subjects"].values())
    (OUT / "quality").mkdir(parents=True, exist_ok=True)
    (OUT / "quality" / "validation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["totals"], ensure_ascii=False))
    for s, v in report["subjects"].items():
        print(f"{s:<6} n={v['nodes']:<5} c={v['contents']:<6} r={v['relations']:<5} scope={v['scope']:<5} miss={v['scope_missing']:<3} cross={v['cross_chapter']:<4} err={len(v['errors'])}")
    print("errors", len(report["errors"]))
    for e in report["errors"][:15]:
        print(" !", e)


if __name__ == "__main__":
    main()
