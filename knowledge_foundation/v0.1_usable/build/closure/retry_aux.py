# -*- coding: utf-8 -*-
"""Retry the relations that had no adjudication result (32 across math/physics),
then keep unresolved ones in auxiliary with an explicit closure_status."""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
sys.path.insert(0, str(OUT / "build" / "closure"))
import fix_relations as fr  # noqa: E402


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def main():
    for folder, subject in fr.SUBJECTS.items():
        ps = fr.pages_of(subject)
        strict_pages = {p: fr.strict(t) for p, t in ps.items()}
        loose_pages = {p: fr.loose(t) for p, t in ps.items()}
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        by_id = {n["node_id"]: n for n in nodes}
        formal = load(OUT / "knowledge_relations" / f"{folder}.jsonl")
        formal_ids = {r["relation_id"] for r in formal}
        aux_path = OUT / "auxiliary" / f"rejected_relations_{folder}.jsonl"
        aux = [r for r in load(aux_path) if r["relation_id"] not in formal_ids]
        print(subject, "aux candidates", len(aux), flush=True)
        if not aux:
            continue
        audit = []
        batches = [aux[i:i + 2] for i in range(0, len(aux), 2)]
        decisions = {}
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def one(batch):
            payload = []
            for r in batch:
                src = by_id.get(r["source_node_id"], {})
                tgt = by_id.get(r["target_node_id"], {})
                cands = fr.candidates_for(r, src, tgt, ps, (r.get("evidence_refs") or [{}])[0].get("page"))
                payload.append({"id": r["relation_id"], "type": r.get("relation_type"),
                                "source": {"name": src.get("canonical_name"), "def": (src.get("description") or "")[:120]},
                                "target": {"name": tgt.get("canonical_name"), "def": (tgt.get("description") or "")[:120]},
                                "current_quote": ((r.get("evidence_refs") or [{}])[0].get("evidence_quote") or "")[:160],
                                "current_page": (r.get("evidence_refs") or [{}])[0].get("page"),
                                "candidates": cands})
            system = f"你是高中{subject}学科知识关系审校员。只依据候选原文判断，不编造。输出 JSON。"
            user = f"""学科：{subject}
待审关系：
{json.dumps(payload, ensure_ascii=False)}
逐条判断：
- supported：某 candidate 的 text 直接支持关系；page 为该 candidate 页；quote 必须从 text 逐字复制连续片段。
- derived：学科上成立但材料无直接证据。
- reject：不成立/方向错误。
拿不准选 derived；不得输出候选之外的 quote。
输出 JSON：{{"items":[{{"id":"","verdict":"","page":0,"quote":"","why":""}}]}}"""
            parsed, err = fr.call([{"role": "system", "content": system}, {"role": "user", "content": user}], max_tokens=4000)
            return batch, (parsed or {}).get("items") or [], err

        with ThreadPoolExecutor(max_workers=4) as ex:
            for f in as_completed([ex.submit(one, b) for b in batches]):
                batch, items, err = f.result()
                for it in items:
                    decisions[it.get("id")] = it
                print("retry batch", len(batch), "got", len(items), "err", err, flush=True)

        remain = []
        for r in aux:
            d = decisions.get(r["relation_id"])
            if not d:
                r["closure_status"] = "unverified_no_evidence"
                remain.append(r)
                audit.append({"entity_type": "knowledge_relation", "entity_id": r["relation_id"], "action": "auxiliary",
                              "field": "closure_status", "before": None, "after": "unverified_no_evidence",
                              "reason": "no model adjudication and no page-verifiable quote"})
                continue
            v = d.get("verdict")
            if v == "supported":
                page = d.get("page")
                quote = (d.get("quote") or "").strip()
                ok = isinstance(page, int) and quote and (fr.strict(quote) in strict_pages.get(page, "") or fr.loose(quote) in loose_pages.get(page, ""))
                if ok:
                    anchored = fr.anchor(ps[page], quote, punct=True) or fr.anchor(ps[page], quote) or quote
                    r["evidence_refs"] = [{"page": page, "evidence_quote": anchored[:800]}]
                    r["evidence_level"] = "source_evidence"
                    r["consumer_use"] = ["path"] if r.get("relation_type") == "prerequisite" else ["related"]
                    formal.append(r)
                    audit.append({"entity_type": "knowledge_relation", "entity_id": r["relation_id"], "action": "update",
                                  "field": "evidence_level", "before": "auxiliary", "after": "source_evidence",
                                  "reason": d.get("why") or "supported by page text"})
                else:
                    r["closure_status"] = "unverified_no_evidence"
                    remain.append(r)
            elif v == "derived":
                r["evidence_level"] = "semantic_derived"
                r["evidence_refs"] = []
                r["reasoning_summary"] = (d.get("why") or "学科语义推导，原始材料无直接证据")[:500]
                r["derivation"] = "closure_retry_adjudication"
                r["consumer_use"] = ["related"]
                if r.get("relation_type") == "prerequisite":
                    r["relation_type"] = "depends_on"
                formal.append(r)
                audit.append({"entity_type": "knowledge_relation", "entity_id": r["relation_id"], "action": "update",
                              "field": "evidence_level", "before": "auxiliary", "after": "semantic_derived",
                              "reason": d.get("why") or "derived"})
            else:
                r["closure_status"] = "rejected"
                r["closure_reason"] = d.get("why") or ""
                remain.append(r)
                audit.append({"entity_type": "knowledge_relation", "entity_id": r["relation_id"], "action": "auxiliary",
                              "field": "closure_status", "before": None, "after": "rejected", "reason": d.get("why") or ""})
        write(OUT / "knowledge_relations" / f"{folder}.jsonl", formal)
        write(aux_path, remain)
        write(OUT / "audit" / f"relations_closure_retry_{folder}.jsonl", audit)
        print(subject, "formal now", len(formal), "aux remain", len(remain), dict(Counter(x.get("closure_status") for x in remain)), flush=True)


if __name__ == "__main__":
    main()
