# -*- coding: utf-8 -*-
"""Stage 1 (parallel): per-subject semantic batches for definition / scope / aliases / identity.

Reads v0.1_complete (read-only), writes work/scope/<folder>/b_*.json.
Resumable and completeness-checked: a batch is rebuilt unless every request id is answered.
Large batches that return malformed JSON are split in half once.
"""
from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
BASE = KF / "v0.1_complete"
OUT = KF / "v0.1_usable"
ENV = Path(r"D:\Project\AITutors\Teaching Script Compiler\.env.local")
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
BATCH = 30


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


def call(messages, max_tokens=12000):
    body = {"model": MODEL, "temperature": 0, "seed": 42, "response_format": {"type": "json_object"},
            "max_tokens": max_tokens, "messages": messages}
    last = ""
    for attempt in range(2):
        try:
            r = requests.post(f"{BASE_URL}/v1/chat/completions",
                              headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
                              json=body, timeout=240)
            if r.status_code != 200:
                last = f"HTTP {r.status_code}"; time.sleep(2 * (attempt + 1)); continue
            txt = r.json()["choices"][0]["message"]["content"]
            m = re.search(r"\{.*\}", txt or "", re.S)
            return json.loads(m.group(0)), None
        except Exception as exc:  # noqa: BLE001
            last = repr(exc); time.sleep(1.5 * (attempt + 1))
    return None, last


def prompt(subject, rows):
    system = (f"你是高中{subject}学科知识体系主编。只依据给定对象与学科常识做规范化，不编造教材事实。"
              "输出必须是合法 JSON：字符串内不要使用英文双引号，不要输出解释或 Markdown。")
    user = f"""学科：{subject}
下面是同一学科的 {len(rows)} 个候选知识对象。请逐对象规范化。

对象：
{json.dumps(rows, ensure_ascii=False)}

对每个对象输出：
1. canonical_name：仅当名称含章节编号、括号说明、明显重复/口语表述时修正；否则原样返回。
2. definition：1–3 句，准确说明“是什么”，可判定；不要空话，不要只重复名称。
3. scope：1–2 句，说明研究对象、适用范围、必要条件或与相邻对象的边界；不要复述 definition。
4. aliases：只列真实同义表达、常用别称、符号；没有则 []；上下位概念不要当别名。
5. duplicate_of：仅当本批次内两个对象是同一知识实体（同义/重复/仅名称不同）时，填另一个对象的 id；包含、组成、前置、相关都不得合并；拿不准填 null。
6. split_note：若一个名称实际包含多个独立对象，用一句话说明；否则空字符串。不要输出新对象。
7. object_kind：knowledge 或 non_knowledge（章节标题、目录条目、练习题标题、纯索引）。
8. confidence：0–1。

输出 JSON（items 数量必须与输入一致，id 不得改写）：
{{"items":[{{"id":"...","canonical_name":"...","node_type":"...","definition":"...","scope":"...","aliases":[],"duplicate_of":null,"split_note":"","object_kind":"knowledge","confidence":0.0}}]}}"""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def payload_of(batch, by_node):
    out = []
    for n in batch:
        cs = sorted(by_node.get(n["node_id"], []), key=lambda c: 0 if c.get("origin_verified") != "unverified" else 1)[:2]
        out.append({"id": n["node_id"], "name": n.get("canonical_name"), "type": n.get("node_type"),
                    "chapter": n.get("chapter_name") or "", "desc": (n.get("description") or "")[:260],
                    "contents": [(c.get("body") or "")[:220] for c in cs]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()
    tasks = []
    meta = {}
    for folder, subject in SUBJECTS:
        rows = json.loads((BASE / "curriculum_structure" / f"{folder}.json").read_text(encoding="utf-8"))
        chapters = sorted([r for r in rows if r.get("structure_type") == "chapter"], key=lambda x: x["ocr_page_start"])
        order = {c["structure_id"]: i for i, c in enumerate(chapters)}
        nodes = load(BASE / "knowledge_nodes" / f"{folder}.jsonl")
        contents = load(BASE / "knowledge_contents" / f"{folder}.jsonl")
        by_node = {}
        for c in contents:
            for nid in c.get("related_node_ids") or []:
                by_node.setdefault(nid, []).append(c)
        nodes.sort(key=lambda n: (order.get(n.get("structure_id"), 999), n["node_id"]))
        meta[folder] = (subject, by_node)
        d = OUT / "work" / "scope" / folder
        d.mkdir(parents=True, exist_ok=True)
        for i in range(0, len(nodes), BATCH):
            tasks.append((folder, i // BATCH, nodes[i:i + BATCH]))

    def run_one(folder, subject, batch):
        parsed, err = call(prompt(subject, payload_of(batch, meta[folder][1])))
        items = (parsed or {}).get("items") or []
        return [x for x in items if isinstance(x, dict) and x.get("id")], err

    def work(folder, i, batch):
        subject = meta[folder][0]
        p = OUT / "work" / "scope" / folder / f"b_{i:03d}.json"
        req = [n["node_id"] for n in batch]
        if p.exists():
            try:
                old = json.loads(p.read_text(encoding="utf-8"))
                if set(old.get("request_ids") or []) == set(req) and set(x.get("id") for x in old.get("items") or []) >= set(req):
                    return folder, i, len(old["items"]), "skip"
            except Exception:  # noqa: BLE001
                pass
        items, err = run_one(folder, subject, batch)
        if len(items) < len(batch) and len(batch) > 10:
            mid = len(batch) // 2
            a, e2 = run_one(folder, subject, batch[:mid])
            b, e3 = run_one(folder, subject, batch[mid:])
            items = a + b
            err = f"{err} | split: {e2} | {e3}"
        cov = len(set(x.get("id") for x in items) & set(req))
        p.write_text(json.dumps({"subject": subject, "batch": i, "request_ids": req,
                                 "items": items, "error": err, "coverage": f"{cov}/{len(req)}"},
                                ensure_ascii=False, indent=2), encoding="utf-8")
        return folder, i, len(items), f"built {cov}/{len(req)}" + ("" if cov == len(req) else " PARTIAL")

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(work, f, i, b) for f, i, b in tasks]
        done = 0
        for f in as_completed(futs):
            folder, i, n, status = f.result()
            done += 1
            if done % 10 == 0 or status.startswith("built"):
                print(f"[{done}/{len(tasks)}] {folder} b{i:03d} items={n} {status} elapsed={round(time.time()-t0,1)}s", flush=True)


if __name__ == "__main__":
    main()
