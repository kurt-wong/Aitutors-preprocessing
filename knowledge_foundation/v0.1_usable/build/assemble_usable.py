# -*- coding: utf-8 -*-
"""Stage 4: build v0.1_usable from consolidated nodes, contents, relations and subject maps.

Formal layers only contain consumable data; unverified contents and weak relations go to
quarantine/auxiliary. Every change is written to audit/.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
BASE = KF / "v0.1_complete"
OUT = KF / "v0.1_usable"
WORK = OUT / "work"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
REL_TYPES = {"prerequisite", "part_of", "has_part", "is_a", "derives_from", "applies_to", "contrasts_with",
             "related_to", "depends_on", "explains", "equivalent_to", "causes"}


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def nk(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def main():
    summary = {}
    all_aux_unverified = []
    all_aux_weak = []
    all_aux_split = []
    for folder, subject in SUBJECTS:
        nodes = load(WORK / "consolidated" / f"{folder}_nodes.jsonl")
        contents = load(WORK / "consolidated" / f"{folder}_contents.jsonl")
        relations = load(WORK / "consolidated" / f"{folder}_relations.jsonl")
        audit = load(WORK / "consolidated" / f"{folder}_audit.jsonl")
        qnodes = load(WORK / "consolidated" / f"{folder}_quarantine_nodes.jsonl")
        base_q = load(BASE / "quarantine" / f"{folder}.jsonl")
        base_prov = load(BASE / "provenance" / f"{folder}.jsonl")
        mapd = json.loads((WORK / "maps" / f"{folder}.json").read_text(encoding="utf-8")) if (WORK / "maps" / f"{folder}.json").exists() else {}

        node_by_id = {n["node_id"]: n for n in nodes}
        audit_rows = list(audit)

        def note(entity_type, eid, action, field=None, before=None, after=None, reason=""):
            audit_rows.append({"entity_type": entity_type, "entity_id": eid, "action": action, "field": field,
                               "before": before, "after": after, "reason": reason})

        # ---------- nodes ----------
        for n in nodes:
            n["object_kind"] = "knowledge"
            n["semantic_status"] = "consolidated" if (n.get("scope") or "").strip() else "consolidated_scope_missing"
            n["subject"] = n.get("subject") or subject
            n["status"] = n.get("status") or "candidate"
            n["aliases"] = [a for a in dict.fromkeys(n.get("aliases") or []) if a and a != n.get("canonical_name")][:8]
            if not (n.get("scope") or "").strip():
                n["quality_flags"] = list(dict.fromkeys((n.get("quality_flags") or []) + ["scope_missing"]))
            if not (n.get("description") or "").strip():
                n["quality_flags"] = list(dict.fromkeys((n.get("quality_flags") or []) + ["definition_missing"]))
            n["updated_version"] = "V0.1-usable"

        # ---------- contents: formal vs auxiliary ----------
        formal_contents = []
        unverified = []
        for c in contents:
            if c.get("origin_verified") == "unverified":
                q = dict(c)
                q["quarantine_reason"] = ["content_source_unverifiable"]
                q["quarantine_version"] = "V0.1-usable"
                unverified.append(q)
                all_aux_unverified.append({"subject": subject, **q})
                continue
            level = {"verbatim_on_page": "verbatim_source",
                     "paraphrase_with_source_quote": "faithful_paraphrase_with_quote",
                     "paraphrase_page_confirmed": "page_confirmed_explanation"}.get(c.get("origin_verified"), "normalized_explanation")
            c["evidence_level"] = level
            c["consumer_tier"] = "fact" if level in ("verbatim_source", "faithful_paraphrase_with_quote") else "explanation"
            c["status"] = c.get("status") or "candidate"
            c["subject"] = c.get("subject") or subject
            formal_contents.append(c)

        # content coverage per node
        node_ids = {n["node_id"] for n in nodes}
        formal_contents = [c for c in formal_contents if any(i in node_ids for i in (c.get("related_node_ids") or []))]
        by_node = defaultdict(int)
        for c in formal_contents:
            for nid in c.get("related_node_ids") or []:
                by_node[nid] += 1
        generated = 0
        for n in nodes:
            if by_node.get(n["node_id"], 0) > 0:
                continue
            body = (n.get("description") or "").strip()
            if len(body) < 8:
                body = (n.get("scope") or "").strip()
            if len(body) < 8:
                n["quality_flags"] = list(dict.fromkeys((n.get("quality_flags") or []) + ["no_content"]))
                continue
            cid = f"kfcd:{subject}:{sha(n['node_id'] + body)}"
            formal_contents.append({
                "content_id": cid, "subject": subject, "content_type": "definition",
                "title": n.get("canonical_name"), "body": body[:1000],
                "related_node_ids": [n["node_id"]],
                "source_refs": [], "content_origin": "normalized_explanation",
                "origin_verified": "semantic_consolidation", "evidence_level": "semantic_consolidation",
                "consumer_tier": "explanation", "status": "explanation_only", "confidence": 0.6,
                "quality_flags": ["generated_from_node_definition"],
            })
            generated += 1
            note("knowledge_content", cid, "create", "definition", None, "generated", "node had no formal content; definition from consolidated node")

        # ---------- relations ----------
        formal_rels = []
        weak = []
        for r in relations:
            if "weak_evidence" in (r.get("quality_flags") or []):
                q = dict(r)
                q["quarantine_reason"] = ["weak_evidence_relation"]
                q["quarantine_version"] = "V0.1-usable"
                weak.append(q)
                all_aux_weak.append({"subject": subject, **q})
                continue
            if r["source_node_id"] not in node_by_id or r["target_node_id"] not in node_by_id:
                continue
            ev = (r.get("evidence_refs") or [{}])[0]
            has_quote = bool((ev.get("evidence_quote") or "").strip()) and bool(ev.get("page"))
            r["evidence_level"] = "source_evidence" if has_quote else "semantic_derived"
            if r["evidence_level"] == "semantic_derived":
                r["derivation"] = r.get("derivation") or "baseline_without_verifiable_quote"
                if not (r.get("reasoning_summary") or "").strip():
                    r["reasoning_summary"] = "原始关系记录缺少可核验引文；仅作关联参考，不作为前置依据。"
            r["relation_scope"] = "semantic"
            r["subject"] = subject
            if r.get("relation_type") not in REL_TYPES:
                r["relation_type"] = "related_to"
            if r.get("relation_type") == "prerequisite" and r["evidence_level"] != "source_evidence":
                note("knowledge_relation", r["relation_id"], "update", "relation_type", "prerequisite", "depends_on", "derived prerequisite cannot gate learning path")
                r["relation_type"] = "depends_on"
            r["consumer_use"] = ["path"] if (r["evidence_level"] == "source_evidence" and r["relation_type"] in ("prerequisite",)) else ["related"]
            formal_rels.append(r)

        # subject map: domains + cross relations
        name_index = defaultdict(set)
        for n in nodes:
            for nm in [n.get("canonical_name")] + (n.get("aliases") or []):
                if nm:
                    name_index[nk(nm)].add(n["node_id"])
        domains = []
        for d in mapd.get("domains") or []:
            ids = []
            for nm in d.get("node_names") or []:
                hits = name_index.get(nk(nm))
                if hits and len(hits) == 1:
                    ids.append(next(iter(hits)))
            domains.append({"name": d.get("name"), "description": d.get("description") or "",
                            "node_ids": list(dict.fromkeys(ids)), "node_count": len(set(ids))})
        added = 0
        existing = {(r["source_node_id"], r["target_node_id"], r["relation_type"]) for r in formal_rels}
        for m in mapd.get("cross_relations") or []:
            s = name_index.get(nk(m.get("source")))
            t = name_index.get(nk(m.get("target")))
            typ = m.get("type")
            conf = float(m.get("confidence") or 0)
            if not s or not t or len(s) != 1 or len(t) != 1 or typ not in REL_TYPES or conf < 0.6:
                continue
            s, t = next(iter(s)), next(iter(t))
            if s == t or (s, t, typ) in existing:
                continue
            if typ == "prerequisite":
                typ = "depends_on"
            existing.add((s, t, typ))
            rid = f"kfcm:{subject}:{sha(s + t + typ)}"
            formal_rels.append({
                "relation_id": rid, "subject": subject, "source_node_id": s, "target_node_id": t,
                "relation_type": typ, "relation_scope": "semantic", "evidence_level": "semantic_derived",
                "evidence_refs": [], "reasoning_summary": (m.get("why") or "")[:500],
                "confidence": conf, "status": "candidate", "consumer_use": ["related"],
                "derivation": "subject_semantic_map",
            })
            note("knowledge_relation", rid, "create", "relation", None, typ, "subject semantic map: " + (m.get("why") or "")[:120])
            added += 1

        # dedupe relations (prefer source_evidence)
        dedup = {}
        for r in formal_rels:
            k = (r["source_node_id"], r["target_node_id"], r["relation_type"])
            if k not in dedup or (dedup[k].get("evidence_level") != "source_evidence" and r.get("evidence_level") == "source_evidence"):
                dedup[k] = r
        formal_rels = list(dedup.values())

        # split candidates to auxiliary
        for n in nodes:
            if "split_candidate" in (n.get("quality_flags") or []):
                all_aux_split.append({"subject": subject, "node_id": n["node_id"], "name": n.get("canonical_name"),
                                      "split_note": n.get("split_note"), "scope": n.get("scope")})

        # ---------- provenance ----------
        want = {("knowledge_node", n["node_id"]) for n in nodes}
        want |= {("knowledge_content", c["content_id"]) for c in formal_contents}
        prov = [p for p in base_prov if (p.get("entity_type"), p.get("entity_id")) in want]
        prov_ids = {(p.get("entity_type"), p.get("entity_id")) for p in prov}
        for n in nodes:
            if ("knowledge_node", n["node_id"]) not in prov_ids:
                prov.append({"entity_type": "knowledge_node", "entity_id": n["node_id"], "subject": subject,
                             "source_document": subject, "source_document_hash": "", "source_page": None,
                             "global_page": None, "part_index": None, "block_id": None, "block_label": None,
                             "bbox": None, "reading_order": None, "text_or_structure": n.get("canonical_name") or "",
                             "provenance_status": "derived_no_page"})
        for c in formal_contents:
            if ("knowledge_content", c["content_id"]) not in prov_ids:
                prov.append({"entity_type": "knowledge_content", "entity_id": c["content_id"], "subject": subject,
                             "source_document": subject, "source_document_hash": "", "source_page": None,
                             "global_page": None, "part_index": None, "block_id": None, "block_label": None,
                             "bbox": None, "reading_order": None, "text_or_structure": (c.get("body") or "")[:200],
                             "provenance_status": "derived_no_page"})

        # ---------- quarantine ----------
        q = list(base_q)
        for x in qnodes:
            x = dict(x)
            x["quarantine_reason"] = ["model_non_knowledge"]
            x["quarantine_version"] = "V0.1-usable"
            q.append({"entity_type": "knowledge_node", **x})
        for x in unverified:
            q.append({"entity_type": "knowledge_content", **x})

        # ---------- write ----------
        write(OUT / "knowledge_nodes" / f"{folder}.jsonl", nodes)
        write(OUT / "knowledge_contents" / f"{folder}.jsonl", formal_contents)
        write(OUT / "knowledge_relations" / f"{folder}.jsonl", formal_rels)
        write(OUT / "provenance" / f"{folder}.jsonl", prov)
        write(OUT / "quarantine" / f"{folder}.jsonl", q)
        write(OUT / "audit" / f"{folder}.jsonl", audit_rows)
        (OUT / "quality" / f"{folder}_map.json").write_text(json.dumps({"subject": subject, "domains": domains,
                                                                        "gaps": mapd.get("gaps") or []}, ensure_ascii=False, indent=2), encoding="utf-8")

        scope_n = sum(1 for n in nodes if (n.get("scope") or "").strip())
        aliases_n = sum(1 for n in nodes if n.get("aliases"))
        cross = sum(1 for r in formal_rels if node_by_id.get(r["source_node_id"], {}).get("structure_id") !=
                    node_by_id.get(r["target_node_id"], {}).get("structure_id"))
        summary[subject] = {
            "nodes": len(nodes), "scope": scope_n, "aliases": aliases_n,
            "contents": len(formal_contents), "generated_definitions": generated,
            "relations": len(formal_rels), "map_relations_added": added,
            "source_evidence_rels": sum(1 for r in formal_rels if r.get("evidence_level") == "source_evidence"),
            "derived_rels": sum(1 for r in formal_rels if r.get("evidence_level") == "semantic_derived"),
            "cross_chapter": cross,
            "quarantined": len(q), "weak_relations": len(weak), "unverified_contents": len(unverified),
            "domains": len(domains), "domain_nodes": sum(d["node_count"] for d in domains),
            "scope_missing": len(nodes) - scope_n,
        }
        print(subject, summary[subject], flush=True)

    write(OUT / "auxiliary" / "unverified_contents.jsonl", all_aux_unverified)
    write(OUT / "auxiliary" / "weak_relations.jsonl", all_aux_weak)
    write(OUT / "auxiliary" / "split_candidates.jsonl", all_aux_split)
    (OUT / "quality" / "coverage.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    totals = Counter()
    for s in summary.values():
        for k in ("nodes", "contents", "relations", "quarantined", "domains"):
            totals[k] += s[k]
    print("TOTALS", dict(totals))


if __name__ == "__main__":
    main()
