# -*- coding: utf-8 -*-
"""One consolidated object per subject with source excerpt, for the delivery report's semantic spot-check."""
import hashlib
import json
import re
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
OCR = KF / "01_ocr"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]
OCR_NAME = {"chemistry": "化学", "history": "历史", "geography": "地理", "politics": "政治",
            "mathematics": "数学", "physics": "物理", "biology": "生物", "english": "英语", "chinese": "语文"}


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def h(s):
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


def pages(folder):
    text = (OCR / OCR_NAME[folder] / "merged.md").read_text(encoding="utf-8")
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"<!-- page (\d+) -->", line.strip())
        if m:
            cur = int(m.group(1)); out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def main():
    lines = ["# 语义抽查（每科 1 个对象，定义/边界 + 原文页）", ""]
    for folder, subject in SUBJECTS:
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        contents = load(OUT / "knowledge_contents" / f"{folder}.jsonl")
        by = {}
        for c in contents:
            for nid in c.get("related_node_ids") or []:
                by.setdefault(nid, []).append(c)
        n = sorted(nodes, key=lambda x: h(subject + "|" + x["node_id"]))[0]
        page = next((r.get("page") for r in n.get("source_refs") or [] if r.get("page")), None)
        ps = pages(folder).get(page, "")
        pos = ps.find(n.get("canonical_name", ""))
        excerpt = ps[max(0, pos - 60): pos + 260] if pos >= 0 else ps[:260]
        c = (by.get(n["node_id"]) or [{}])[0]
        lines += [f"## {subject}: {n.get('canonical_name')}",
                  f"- type: {n.get('node_type')} | page: {page}",
                  f"- definition: {n.get('description')}",
                  f"- scope: {n.get('scope')}",
                  f"- content: [{c.get('consumer_tier')}/{c.get('evidence_level')}] {(c.get('body') or '')[:120]}",
                  f"- excerpt: {excerpt.replace(chr(10), ' ')[:300]}", ""]
    (OUT / "quality" / "semantic_spotcheck.md").write_text("\n".join(lines), encoding="utf-8")
    print("wrote", len(lines))


if __name__ == "__main__":
    main()
