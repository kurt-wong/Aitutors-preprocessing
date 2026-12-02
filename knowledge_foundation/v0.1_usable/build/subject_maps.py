# -*- coding: utf-8 -*-
"""Stage 3: whole-subject semantic map and cross-chapter relation proposals.

Reads work/consolidated/*, writes work/maps/<folder>.json.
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
REL_TYPES = {"prerequisite", "part_of", "has_part", "is_a", "derives_from", "applies_to", "contrasts_with",
             "related_to", "depends_on", "explains", "equivalent_to", "causes"}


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


def call(messages, max_tokens=16000):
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
            m = re.search(r"\{.*\}", txt or "", re.S)
            return json.loads(m.group(0)), None
        except Exception as exc:  # noqa: BLE001
            last = repr(exc); time.sleep(2 * (attempt + 1))
    return None, last


def build_one(folder, subject):
    nodes = load(WORK / "consolidated" / f"{folder}_nodes.jsonl")
    struct = json.loads((BASE / "curriculum_structure" / f"{folder}.json").read_text(encoding="utf-8"))
    chapters = sorted([r for r in struct if r.get("structure_type") == "chapter"], key=lambda x: x["ocr_page_start"])
    by_ch = defaultdict(list)
    for n in nodes:
        by_ch[n.get("structure_id") or "unknown"].append(n)
    lines = []
    for c in chapters:
        ns = by_ch.get(c["structure_id"], [])
        if not ns:
            continue
        lines.append(f"## {c['name']}")
        for n in ns:
            lines.append(f"- {n.get('canonical_name')} ({n.get('node_type')})")
    inventory = "\n".join(lines)
    system = f"你是高中{subject}课程与知识体系主编。从整科角度组织知识，不编造教材事实。只输出 JSON。"
    user = f"""学科：{subject}
课程章节与知识对象（按章分组）：
{inventory}

任务：
1. domains：给出 4–6 个核心知识领域（不是章节复述），每个含 name、description（1–2 句）、node_names（8–25 个，名称必须来自上面列表）。
2. cross_relations：给出 15–25 条真实存在的知识关系，尤其是跨章节、跨模块关系。每条含 source、target（必须是上面名称）、type、why（为什么成立，1 句）、confidence(0–1)。
   type 只能取：prerequisite, depends_on, derives_from, explains, applies_to, contrasts_with, part_of, has_part, is_a, equivalent_to, related_to。
   规则：同章相邻不是关系；仅名称相似不是关系；prerequisite 必须是真的学习前置；拿不准不要输出。
3. gaps：最多 8 条，指出该科知识覆盖/组织上的真实缺口。

输出 JSON：
{{"domains":[{{"name":"","description":"","node_names":[]}}],"cross_relations":[{{"source":"","target":"","type":"","why":"","confidence":0.0}}],"gaps":[]}}"""
    parsed, err = call([{"role": "system", "content": system}, {"role": "user", "content": user}])
    if not parsed or not (parsed.get("domains")):
        user2 = user + "\n注意：上一次输出不是合法 JSON 或过长。请只输出精简、合法 JSON：domains 4 个、cross_relations 15 条；字符串内不要使用英文双引号，不要输出任何解释。"
        parsed, err2 = call([{"role": "system", "content": system}, {"role": "user", "content": user2}])
        err = f"{err} | concise: {err2}"
    parsed = parsed or {}
    (WORK / "maps" / f"{folder}.json").write_text(json.dumps({"subject": subject, "domains": parsed.get("domains") or [],
                                                              "cross_relations": parsed.get("cross_relations") or [],
                                                              "gaps": parsed.get("gaps") or [], "error": err},
                                                             ensure_ascii=False, indent=2), encoding="utf-8")
    return subject, len(parsed.get("domains") or []), len(parsed.get("cross_relations") or []), err


def main():
    from concurrent.futures import ThreadPoolExecutor, as_completed
    (WORK / "maps").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(build_one, f, s) for f, s in SUBJECTS]
        for f in as_completed(futs):
            subject, d, r, err = f.result()
            print(f"{subject}: domains={d} relations={r} err={err}", flush=True)


if __name__ == "__main__":
    main()
