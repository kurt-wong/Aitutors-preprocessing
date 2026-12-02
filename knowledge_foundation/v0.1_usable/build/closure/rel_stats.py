# -*- coding: utf-8 -*-
"""Reproduce MIMO-style page-anchor statistics for math/physics source_evidence relations."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
OCR = KF / "01_ocr"
NAMES = {"mathematics": "数学", "physics": "物理"}
WS = re.compile(r"[\s\u3000]+")
PUNCT = re.compile(r"[\s\u3000\-—_=~·•,，。；;:：\"'“”‘’()（）\[\]【】<>《》|/\\、]+")


def strict(s):
    return WS.sub("", s or "")


def loose(s):
    return PUNCT.sub("", (s or "").lower())


def pages(subj):
    text = (OCR / subj / "merged.md").read_text(encoding="utf-8")
    out, cur = {}, None
    for line in text.splitlines():
        m = re.match(r"<!-- page (\d+) -->", line.strip())
        if m:
            cur = int(m.group(1)); out[cur] = []
        elif cur is not None:
            out[cur].append(line)
    return {k: "\n".join(v) for k, v in out.items()}


def partial(q, p):
    q = loose(q)
    p = loose(p)
    if len(q) < 10:
        return False
    grams = {q[i:i + 6] for i in range(len(q) - 5)}
    if not grams:
        return False
    hit = sum(1 for g in grams if g in p)
    return hit / len(grams) >= 0.45


def main():
    for folder, subj in NAMES.items():
        ps = pages(subj)
        strict_pages = {p: strict(t) for p, t in ps.items()}
        loose_pages = {p: loose(t) for p, t in ps.items()}
        rels = [json.loads(l) for l in (OUT / "knowledge_relations" / f"{folder}.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        se = [r for r in rels if r.get("evidence_level") == "source_evidence"]
        c = Counter()
        rows = []
        for r in se:
            ev = (r.get("evidence_refs") or [{}])[0]
            page = ev.get("page")
            q = ev.get("evidence_quote") or ""
            sq, lq = strict(q), loose(q)
            if page and sq and sq in strict_pages.get(page, ""):
                c["same_strict"] += 1; status = "same_strict"
            elif page and lq and lq in loose_pages.get(page, ""):
                c["same_loose"] += 1; status = "same_loose"
            else:
                hit = [p for p, t in strict_pages.items() if sq and sq in t] if len(sq) >= 8 else []
                hit2 = [p for p, t in loose_pages.items() if lq and lq in t] if len(lq) >= 8 else []
                hits = sorted(set(hit + hit2))
                if hits:
                    c["wrong_page"] += 1; status = "wrong_page"
                elif page and partial(q, ps.get(page, "")):
                    c["partial"] += 1; status = "partial"
                else:
                    # partial on any page?
                    anyp = [p for p in ps if partial(q, ps[p])]
                    if anyp:
                        c["partial_other"] += 1; status = "partial_other"
                    else:
                        c["true_miss"] += 1; status = "true_miss"
            rows.append({"relation_id": r["relation_id"], "page": page, "quote": q, "status": status,
                         "hits": hits if status in ("wrong_page",) else []})
        print(subj, "source_evidence", len(se), dict(c))
        (OUT / "work" / "closure").mkdir(parents=True, exist_ok=True)
        (OUT / "work" / "closure" / f"{folder}_anchor_stats.json").write_text(json.dumps({"subject": subj, "counts": dict(c), "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
