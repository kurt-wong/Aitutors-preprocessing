# -*- coding: utf-8 -*-
"""Stage 2: apply scope results, merge duplicates, adjudicate near-duplicate clusters.

Reads work/scope/*, writes work/consolidated/<folder>_{nodes,contents,relations}.jsonl
and <folder>_audit.jsonl. Original v0.1_complete stays read-only.
"""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from pathlib import Path

import requests

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
BASE = KF / "v0.1_complete"
OUT = KF / "v0.1_usable"
WORK = OUT / "work"
ENV = Path(r"D:\Project\AITutors\Teaching Script Compiler\.env.local")

SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
ALLOWED_TYPES = {"concept", "principle", "law", "theory", "method", "model", "process", "experiment", "phenomenon",
                 "formula", "skill", "property", "reaction", "application", "event", "institution", "language_rule",
                 "text_type", "other"}


def cfg():
    d = {}
    for line in ENV.read_text(encoding="utf-8").splitlines():
        if "=" in line and line.strip().startswith("TSC_LLM_"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d["TSC_LLM_BASE_URL"].rstrip("/"), d["TSC_LLM_MODEL"], d["TSC_LLM_API_KEY"]


BASE_URL, MODEL, KEY = cfg()


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write(p, rows):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")


def nk(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def call(messages, max_tokens=6000):
    body = {"model": MODEL, "temperature": 0, "seed": 42, "response_format": {"type": "json_object"},
            "max_tokens": max_tokens, "messages": messages}
    last = ""
    for attempt in range(3):
        try:
            r = requests.post(f"{BASE_URL}/v1/chat/completions",
                              headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
                              json=body, timeout=300)
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"; time.sleep(2 * (attempt + 1)); continue
            txt = r.json()["choices"][0]["message"]["content"]
            s = (txt or "").strip()
            try:
                parsed = json.loads(s)
            except Exception:  # noqa: BLE001
                m = re.search(r"[\[{].*[\]}]", s, re.S)
                if not m:
                    raise ValueError("no JSON found")
                parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                parsed = {"merges": parsed}
            return parsed, None
        except Exception as exc:  # noqa: BLE001
            last = repr(exc); time.sleep(2 * (attempt + 1))
    return None, last


def clusters_of(nodes):
    grams = {}
    idx = defaultdict(set)
    for n in nodes:
        k = nk(n.get("canonical_name"))
        g = {k[i:i + 2] for i in range(max(0, len(k) - 1))}
        grams[n["node_id"]] = g
        for x in g:
            idx[x].add(n["node_id"])
    parent = {n["node_id"]: n["node_id"] for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_id = {n["node_id"]: n for n in nodes}
    for i, n in enumerate(nodes):
        a = n["node_id"]; ka = nk(n.get("canonical_name"))
        cand = set()
        for g in grams[a]:
            cand |= idx[g]
        for b in cand:
            if b <= a:
                continue
            kb = nk(by_id[b].get("canonical_name"))
            if not ka or not kb:
                continue
            ga, gb = grams[a], grams[b]
            inter = len(ga & gb)
            jac = inter / max(1, len(ga | gb))
            contain = (ka in kb and len(kb) - len(ka) <= 5) or (kb in ka and len(ka) - len(kb) <= 5)
            if jac >= 0.62 or contain:
                union(a, b)
    groups = defaultdict(list)
    for n in nodes:
        groups[find(n["node_id"])].append(n)
    out = [v for v in groups.values() if 2 <= len(v) <= 10]
    out.sort(key=lambda v: -len(v))
    return out[:40]


def merge_prompt(subject, clusters):
    system = f"你是高中{subject}学科知识体系主编。判断每组名称是否指同一知识实体。只输出 JSON。"
    user = f"""学科：{subject}
下面是疑似重复的知识对象组。请逐组判断是否应合并。

{json.dumps(clusters, ensure_ascii=False)}

规则：
- 同一知识实体的不同名称/写法/符号 → 合并；
- 上下位概念、组成关系、前置关系、相近但不同对象 → 不合并；
- 拿不准 → 不合并。
输出 JSON：
{{"merges":[{{"keep":"保留的对象 id","merge":"被合并的对象 id","reason":"一句话","confidence":0.0}}]}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def main():
    import sys
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    WORK.mkdir(parents=True, exist_ok=True)
    for folder, subject in SUBJECTS:
        if only and folder != only:
            continue
        nodes = load(BASE / "knowledge_nodes" / f"{folder}.jsonl")
        contents = load(BASE / "knowledge_contents" / f"{folder}.jsonl")
        relations = load(BASE / "knowledge_relations" / f"{folder}.jsonl")
        by_id = {n["node_id"]: n for n in nodes}
        audit = []
        q_nonknowledge = []

        def note(eid, action, field=None, before=None, after=None, reason=""):
            audit.append({"entity_type": "knowledge_node", "entity_id": eid, "action": action,
                          "field": field, "before": before, "after": after, "reason": reason})

        # ---------- apply scope batches ----------
        seen_ids = set()
        for p in sorted((WORK / "scope" / folder).glob("b_*.json")):
            d = json.loads(p.read_text(encoding="utf-8"))
            for it in d.get("items") or []:
                nid = it.get("id")
                n = by_id.get(nid)
                if not n or nid in seen_ids:
                    continue
                seen_ids.add(nid)
                conf = float(it.get("confidence") or 0)
                newname = (it.get("canonical_name") or "").strip()
                if newname and newname != n.get("canonical_name"):
                    note(nid, "rename", "canonical_name", n.get("canonical_name"), newname, "semantic consolidation")
                    n["canonical_name"] = newname[:120]
                definition = (it.get("definition") or "").strip()
                if len(definition) >= 8 and nk(definition) != nk(n.get("description")):
                    note(nid, "update", "description", (n.get("description") or "")[:200], definition[:200], "semantic consolidation")
                    n["description"] = definition[:600]
                scope = (it.get("scope") or "").strip()
                if len(scope) >= 8:
                    note(nid, "update", "scope", (n.get("scope") or "")[:200], scope[:200], "semantic boundary")
                    n["scope"] = scope[:600]
                aliases = [a.strip() for a in (it.get("aliases") or []) if isinstance(a, str) and a.strip()]
                if aliases:
                    merged = list(dict.fromkeys((n.get("aliases") or []) + aliases))
                    merged = [a for a in merged if a and a != n.get("canonical_name")][:8]
                    if merged != (n.get("aliases") or []):
                        note(nid, "update", "aliases", (n.get("aliases") or [])[:5], merged[:5], "semantic aliases")
                        n["aliases"] = merged
                t = (it.get("node_type") or "").strip()
                if t in ALLOWED_TYPES and t != n.get("node_type"):
                    note(nid, "update", "node_type", n.get("node_type"), t, "semantic consolidation")
                    n["node_type"] = t
                if (it.get("object_kind") or "knowledge") == "non_knowledge" and conf >= 0.75:
                    q_nonknowledge.append({"node_id": nid, "reason": "model_non_knowledge", "confidence": conf})
                    note(nid, "quarantine", "object_kind", "knowledge", "non_knowledge", "not a knowledge entity")
                note_dup = it.get("duplicate_of")
                if note_dup and note_dup in by_id and note_dup != nid and conf >= 0.75:
                    n.setdefault("_dup_targets", []).append(note_dup)
                split_note = (it.get("split_note") or "").strip()
                if split_note:
                    n["quality_flags"] = list(dict.fromkeys((n.get("quality_flags") or []) + ["split_candidate"]))
                    n["split_note"] = split_note[:300]
                    note(nid, "flag", "split_note", None, split_note[:200], "possible mixed object")

        # ---------- union-find merges from duplicate_of ----------
        parent = {n["node_id"]: n["node_id"] for n in nodes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]; x = parent[x]
            return x

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for n in nodes:
            for t in n.pop("_dup_targets", []) or []:
                if t in parent:
                    union(n["node_id"], t)

        groups = defaultdict(list)
        for n in nodes:
            groups[find(n["node_id"])].append(n)
        merged_nodes = []
        for g in groups.values():
            survivor = max(g, key=lambda x: (len(x.get("description") or ""), -len(x["node_id"])))
            for other in g:
                if other is survivor:
                    continue
                note(survivor["node_id"], "merge", "node", other["node_id"], survivor["node_id"], "duplicate knowledge entity")
                survivor["aliases"] = list(dict.fromkeys((survivor.get("aliases") or []) + [other.get("canonical_name")] + (other.get("aliases") or [])))
                survivor["aliases"] = [a for a in survivor["aliases"] if a and a != survivor.get("canonical_name")][:8]
                survivor["related_chapter_ids"] = list(dict.fromkeys((survivor.get("related_chapter_ids") or []) + (other.get("related_chapter_ids") or []) + ([other.get("structure_id")] if other.get("structure_id") else [])))
                survivor["merged_from"] = list(dict.fromkeys((survivor.get("merged_from") or []) + [other["node_id"]]))
                by_id[other["node_id"]] = survivor
            merged_nodes.append(survivor)
        # dedupe node list
        uniq = {}
        for n in merged_nodes:
            uniq[n["node_id"]] = n
        merged_nodes = list(uniq.values())

        # ---------- remap contents / relations ----------
        for c in contents:
            ids = [by_id.get(i, {}).get("node_id", i) for i in (c.get("related_node_ids") or [])]
            c["related_node_ids"] = list(dict.fromkeys(ids))
        contents = [c for c in contents if c.get("related_node_ids")]
        for r in relations:
            r["source_node_id"] = by_id.get(r["source_node_id"], {}).get("node_id", r["source_node_id"])
            r["target_node_id"] = by_id.get(r["target_node_id"], {}).get("node_id", r["target_node_id"])
        relations = [r for r in relations if r["source_node_id"] != r["target_node_id"]]
        # dedupe relations by (s,t,type)
        seen = set(); rel2 = []
        for r in relations:
            k = (r["source_node_id"], r["target_node_id"], r.get("relation_type"))
            if k in seen:
                continue
            seen.add(k); rel2.append(r)
        relations = rel2

        # ---------- near-duplicate clusters ----------
        clusters = clusters_of(merged_nodes)
        if clusters:
            payload = [[{"id": n["node_id"], "name": n.get("canonical_name"), "type": n.get("node_type"),
                         "chapter": n.get("chapter_name"), "desc": (n.get("description") or "")[:80]} for n in cl]
                       for cl in clusters]
            parsed, err = call(merge_prompt(subject, payload))
            merges = (parsed or {}).get("merges") or []
            merge_count = 0
            for m in merges:
                keep, drop = m.get("keep"), m.get("merge")
                conf = float(m.get("confidence") or 0)
                if conf < 0.75 or keep not in by_id or drop not in by_id or keep == drop:
                    continue
                k = by_id[keep]; d = by_id[drop]
                if k["node_id"] == d["node_id"]:
                    continue
                k["aliases"] = [a for a in dict.fromkeys((k.get("aliases") or []) + [d.get("canonical_name")] + (d.get("aliases") or [])) if a and a != k.get("canonical_name")][:8]
                k["merged_from"] = list(dict.fromkeys((k.get("merged_from") or []) + [d["node_id"]]))
                k["related_chapter_ids"] = list(dict.fromkeys((k.get("related_chapter_ids") or []) + ([d.get("structure_id")] if d.get("structure_id") else [])))
                note(k["node_id"], "merge", "node", d["node_id"], k["node_id"], m.get("reason") or "near-duplicate cluster")
                by_id[d["node_id"]] = k
                merge_count += 1
            if merge_count:
                for c in contents:
                    c["related_node_ids"] = list(dict.fromkeys(by_id.get(i, {}).get("node_id", i) for i in c.get("related_node_ids") or []))
                contents = [c for c in contents if c.get("related_node_ids")]
                for r in relations:
                    r["source_node_id"] = by_id.get(r["source_node_id"], {}).get("node_id", r["source_node_id"])
                    r["target_node_id"] = by_id.get(r["target_node_id"], {}).get("node_id", r["target_node_id"])
                relations = [r for r in relations if r["source_node_id"] != r["target_node_id"]]
                seen = set(); rel2 = []
                for r in relations:
                    kk = (r["source_node_id"], r["target_node_id"], r.get("relation_type"))
                    if kk in seen:
                        continue
                    seen.add(kk); rel2.append(r)
                relations = rel2
            print(f"{subject} clusters={len(clusters)} merges={merge_count} err={err}", flush=True)

        # ---------- final node list ----------
        final_ids = {n["node_id"] for n in merged_nodes}
        merged_nodes = [by_id[i] for i in final_ids if i in by_id]
        merged_nodes = [n for n in merged_nodes if n["node_id"] == by_id[n["node_id"]]["node_id"]]
        uniq = {n["node_id"]: n for n in merged_nodes}
        merged_nodes = list(uniq.values())

        # non-knowledge quarantine
        qids = {x["node_id"] for x in q_nonknowledge}
        keep_nodes = []
        qnodes = []
        for n in merged_nodes:
            if n["node_id"] in qids:
                qnodes.append(n)
            else:
                keep_nodes.append(n)
        merged_nodes = keep_nodes

        write(WORK / "consolidated" / f"{folder}_nodes.jsonl", merged_nodes)
        write(WORK / "consolidated" / f"{folder}_contents.jsonl", contents)
        write(WORK / "consolidated" / f"{folder}_relations.jsonl", relations)
        write(WORK / "consolidated" / f"{folder}_audit.jsonl", audit)
        write(WORK / "consolidated" / f"{folder}_quarantine_nodes.jsonl", qnodes)
        scope_n = sum(1 for n in merged_nodes if (n.get("scope") or "").strip())
        print(f"DONE {subject}: nodes={len(merged_nodes)} scope={scope_n} contents={len(contents)} relations={len(relations)} audit={len(audit)} qnodes={len(qnodes)}", flush=True)


if __name__ == "__main__":
    main()
