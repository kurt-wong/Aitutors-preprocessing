# -*- coding: utf-8 -*-
"""Close condition 2: verify/re-anchor every math & physics source_evidence relation.

Order of decisions (no label-only fixes):
  1) quote strict on declared page -> keep, anchor exact
  2) quote loose on declared page -> rewrite quote to exact continuous page span
  3) quote found on another page -> re-anchor page
  4) otherwise ask the model, with continuous candidate passages from the two endpoints'
     pages and the declared page, to decide supported / derived / reject
  5) no acceptable evidence -> auxiliary (unverified), never left as source_evidence
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections import defaultdict
from pathlib import Path

import requests

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
OCR = KF / "01_ocr"
ENV = Path(r"D:\Project\AITutors\Teaching Script Compiler\.env.local")
SUBJECTS = {"mathematics": "数学", "physics": "物理"}
WS = re.compile(r"[\s\u3000]+")
PUNCT = re.compile(r"[\s\u3000\-—_=~·•,，。；;:：\"'“”‘’()（）\[\]【】<>《》|/\\、]+")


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


def strict(s):
    return WS.sub("", s or "")


def loose(s):
    return PUNCT.sub("", (s or "").lower())


def pages_of(subj):
    text = (OCR / subj / "merged.md").read_text(encoding="utf-8")
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"<!-- page (\d+) -->", line.strip())
        if m:
            cur = int(m.group(1)); out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def map_text(raw, punct=False):
    chars, idx = [], []
    for i, ch in enumerate(raw):
        if WS.match(ch):
            continue
        if punct and PUNCT.match(ch):
            continue
        chars.append(ch.lower() if punct else ch)
        idx.append(i)
    return "".join(chars), idx


def anchor(raw, quote, punct=False):
    q = loose(quote) if punct else strict(quote)
    if len(q) < 4:
        return None
    n, idx = map_text(raw, punct)
    pos = n.find(q)
    if pos < 0:
        return None
    return raw[idx[pos]: idx[pos + len(q) - 1] + 1]


def call(messages, max_tokens=6000):
    body = {"model": MODEL, "temperature": 0, "seed": 42, "response_format": {"type": "json_object"},
            "max_tokens": max_tokens, "messages": messages}
    last = ""
    for attempt in range(2):
        try:
            r = requests.post(f"{BASE_URL}/v1/chat/completions",
                              headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
                              json=body, timeout=240)
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"; time.sleep(2); continue
            txt = r.json()["choices"][0]["message"]["content"]
            s = (txt or "").strip()
            try:
                parsed = json.loads(s)
            except Exception:  # noqa: BLE001
                m = re.search(r"[\[{].*[\]}]", s, re.S)
                if not m:
                    raise ValueError("no JSON")
                parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                parsed = {"items": parsed}
            return parsed, None
        except Exception as exc:  # noqa: BLE001
            last = repr(exc); time.sleep(1.5)
    return None, last


def candidates_for(rel, src, tgt, ps, declared):
    names = [x for x in (src.get("canonical_name"), tgt.get("canonical_name")) if x]
    pages = []
    for p in [declared] + [next((r.get("page") for r in (src.get("source_refs") or []) if r.get("page")), None),
                            next((r.get("page") for r in (tgt.get("source_refs") or []) if r.get("page")), None)]:
        if p and p in ps and p not in pages:
            pages.append(p)
    out = []
    for p in pages[:3]:
        text = ps[p]
        for line in text.splitlines():
            l = line.strip()
            if len(l) >= 12 and any(n in l for n in names):
                out.append({"page": p, "text": l[:200]})
        for n in names:
            start = 0
            while len([x for x in out if x["page"] == p]) < 5:
                pos = text.find(n, start)
                if pos < 0:
                    break
                out.append({"page": p, "text": re.sub(r"\s+", " ", text[max(0, pos - 70): pos + 150])})
                start = pos + len(n)
    # search whole subject for both names on one page
    if not out:
        for p, text in ps.items():
            if all(n in text for n in names):
                pos = text.find(names[0])
                out.append({"page": p, "text": re.sub(r"\s+", " ", text[max(0, pos - 70): pos + 170])})
                break
    seen, uniq = set(), []
    for x in out:
        k = (x["page"], x["text"][:60])
        if k in seen:
            continue
        seen.add(k); uniq.append(x)
    return uniq[:6]


def main():
    (OUT / "work" / "closure").mkdir(parents=True, exist_ok=True)
    for folder, subject in SUBJECTS.items():
        ps = pages_of(subject)
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        by_id = {n["node_id"]: n for n in nodes}
        rels = load(OUT / "knowledge_relations" / f"{folder}.jsonl")
        original = [dict(r) for r in rels]
        (OUT / "work" / "closure" / f"original_{folder}_relations.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in original) + "\n", encoding="utf-8")
        strict_pages = {p: strict(t) for p, t in ps.items()}
        loose_pages = {p: loose(t) for p, t in ps.items()}
        audit = []
        need_llm = []
        stats = defaultdict(int)

        def note(rid, action, field=None, before=None, after=None, reason=""):
            audit.append({"entity_type": "knowledge_relation", "entity_id": rid, "action": action,
                          "field": field, "before": before, "after": after, "reason": reason})

        for r in rels:
            if r.get("evidence_level") != "source_evidence":
                continue
            ev = (r.get("evidence_refs") or [{}])[0]
            page = ev.get("page")
            q = ev.get("evidence_quote") or ""
            sq, lq = strict(q), loose(q)
            if page and sq and sq in strict_pages.get(page, ""):
                anchored = anchor(ps[page], q)
                if anchored and anchored != q:
                    r["evidence_refs"] = [{"page": page, "evidence_quote": anchored[:800]}]
                    note(r["relation_id"], "update", "evidence_quote", q[:120], anchored[:120], "anchor exact page span")
                stats["keep_strict"] += 1
                continue
            if page and lq and lq in loose_pages.get(page, ""):
                anchored = anchor(ps[page], q, punct=True)
                if anchored:
                    r["evidence_refs"] = [{"page": page, "evidence_quote": anchored[:800]}]
                    note(r["relation_id"], "update", "evidence_quote", q[:120], anchored[:120], "loose match re-anchored to exact continuous span")
                    stats["reanchor_same_page"] += 1
                    continue
            # other page hit
            hit = []
            if len(sq) >= 8:
                hit += [p for p, t in strict_pages.items() if sq in t]
            if len(lq) >= 8:
                hit += [p for p, t in loose_pages.items() if lq in t]
            hit = sorted(set(hit))
            if hit:
                declared = page or 0
                src = by_id.get(r["source_node_id"], {})
                tgt = by_id.get(r["target_node_id"], {})
                ep = [next((x.get("page") for x in (src.get("source_refs") or []) if x.get("page")), None),
                      next((x.get("page") for x in (tgt.get("source_refs") or []) if x.get("page")), None)]
                pool = [x for x in ep if x] or [declared]
                best = min(hit, key=lambda p: min(abs(p - x) for x in pool + [declared]))
                anchored = anchor(ps[best], q, punct=True) or anchor(ps[best], q)
                if anchored:
                    r["evidence_refs"] = [{"page": best, "evidence_quote": anchored[:800]}]
                    note(r["relation_id"], "update", "page", page, best, "quote located on another page")
                    stats["repage"] += 1
                    continue
            need_llm.append(r)

        # LLM adjudication in batches of 8
        batches = [need_llm[i:i + 8] for i in range(0, len(need_llm), 8)]

        def one_batch(batch):
            payload = []
            cand_map = {}
            for r in batch:
                src = by_id.get(r["source_node_id"], {})
                tgt = by_id.get(r["target_node_id"], {})
                ev = (r.get("evidence_refs") or [{}])[0]
                cands = candidates_for(r, src, tgt, ps, ev.get("page"))
                cand_map[r["relation_id"]] = cands
                payload.append({
                    "id": r["relation_id"], "type": r.get("relation_type"),
                    "source": {"name": src.get("canonical_name"), "def": (src.get("description") or "")[:120],
                               "scope": (src.get("scope") or "")[:120]},
                    "target": {"name": tgt.get("canonical_name"), "def": (tgt.get("description") or "")[:120],
                               "scope": (tgt.get("scope") or "")[:120]},
                    "current_quote": (ev.get("evidence_quote") or "")[:160],
                    "current_page": ev.get("page"),
                    "candidates": cands,
                })
            system = (f"你是高中{subject}学科知识关系审校员。只依据给定候选原文判断关系是否成立，不编造。输出 JSON。")
            user = f"""学科：{subject}
待审关系：
{json.dumps(payload, ensure_ascii=False)}

逐条判断，输出 verdict：
- supported：某个 candidate 的 text 直接支持这条关系。page 必须是该 candidate 的 page；quote 必须从该 text 中逐字复制一个连续片段（不得改写、不得拼接）。
- derived：关系在学科上成立，但给定材料没有直接证据（不要编 quote）。
- reject：关系不成立、方向错误，或只是名称相似/同页相邻。
规则：拿不准选 derived；quote 必须能在候选 text 中找到；不得输出候选之外的文本。
输出 JSON：
{{"items":[{{"id":"...","verdict":"supported|derived|reject","page":0,"quote":"...","why":"..."}}]}}"""
            parsed, err = call([{"role": "system", "content": system}, {"role": "user", "content": user}])
            return batch, (parsed or {}).get("items") or [], err, cand_map

        from concurrent.futures import ThreadPoolExecutor, as_completed
        decisions = {}
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = [ex.submit(one_batch, b) for b in batches]
            for f in as_completed(futs):
                batch, items, err, cand_map = f.result()
                for it in items:
                    decisions[it.get("id")] = it
                print("batch", len(batch), "decisions", len(items), "err", err, flush=True)

        kept = []
        pending = {id(x) for x in need_llm}
        for r in rels:
            rid = r["relation_id"]
            if id(r) not in pending:
                kept.append(r)
                continue
            d = decisions.get(rid)
            if not d:
                note(rid, "quarantine", reason="no verifiable page evidence; adjudication missing")
                stats["aux_no_decision"] += 1
                continue
            verdict = d.get("verdict")
            if verdict == "supported":
                page = d.get("page")
                quote = (d.get("quote") or "").strip()
                ok = isinstance(page, int) and quote and (strict(quote) in strict_pages.get(page, "") or loose(quote) in loose_pages.get(page, ""))
                if ok:
                    anchored = anchor(ps[page], quote, punct=True) or anchor(ps[page], quote) or quote
                    r["evidence_refs"] = [{"page": page, "evidence_quote": anchored[:800]}]
                    r["evidence_level"] = "source_evidence"
                    note(rid, "update", "page/quote", None, f"{page}", d.get("why") or "supported by page text")
                    stats["llm_supported"] += 1
                    kept.append(r)
                else:
                    note(rid, "quarantine", reason="model support quote not verifiable on page")
                    stats["aux_bad_quote"] += 1
            elif verdict == "derived":
                r["evidence_level"] = "semantic_derived"
                r["evidence_refs"] = []
                r["reasoning_summary"] = (d.get("why") or "关系由学科语义推导，原始材料无直接证据")[:500]
                r["derivation"] = "closure_semantic_adjudication"
                r["consumer_use"] = ["related"]
                if r.get("relation_type") == "prerequisite":
                    r["relation_type"] = "depends_on"
                note(rid, "update", "evidence_level", "source_evidence", "semantic_derived", d.get("why") or "derived")
                stats["llm_derived"] += 1
                kept.append(r)
            else:
                note(rid, "quarantine", reason=f"relation rejected: {d.get('why') or ''}")
                stats["llm_rejected"] += 1

        write(OUT / "knowledge_relations" / f"{folder}.jsonl", kept)
        write(OUT / "audit" / f"relations_closure_{folder}.jsonl", audit)
        # auxiliary files
        kept_ids = {r["relation_id"] for r in kept}
        removed = [r for r in rels if r["relation_id"] not in kept_ids and r.get("evidence_level") == "source_evidence"]
        write(OUT / "auxiliary" / f"rejected_relations_{folder}.jsonl", removed)
        print(subject, "source_evidence before", sum(1 for r in original if r.get("evidence_level") == "source_evidence"),
              "after", sum(1 for r in kept if r.get("evidence_level") == "source_evidence"), dict(stats), flush=True)
        (OUT / "work" / "closure" / f"{folder}_decisions.json").write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
