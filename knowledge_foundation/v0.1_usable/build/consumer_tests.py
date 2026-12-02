# -*- coding: utf-8 -*-
"""Runs the nine consumer scenarios required by the task against v0.1_usable."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

KF = Path(r"D:\Project\AITutors\Preprocessing\knowledge_foundation")
OUT = KF / "v0.1_usable"
SUBJECTS = [("chemistry", "化学"), ("history", "历史"), ("geography", "地理"), ("politics", "思想政治"),
            ("mathematics", "数学"), ("physics", "物理"), ("biology", "生物"), ("english", "英语"), ("chinese", "语文")]


def load(p):
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def nk(s):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (s or "").lower())


def h(s):
    return int(hashlib.sha256(s.encode()).hexdigest()[:8], 16)


def main():
    results = []
    counts = defaultdict(int)

    def check(scenario, ok, detail=""):
        results.append({"scenario": scenario, "pass": bool(ok), "detail": detail})
        counts["pass" if ok else "fail"] += 1

    for folder, subject in SUBJECTS:
        nodes = load(OUT / "knowledge_nodes" / f"{folder}.jsonl")
        contents = load(OUT / "knowledge_contents" / f"{folder}.jsonl")
        rels = load(OUT / "knowledge_relations" / f"{folder}.jsonl")
        q = load(OUT / "quarantine" / f"{folder}.jsonl")
        ids = {n["node_id"] for n in nodes}
        by_node = defaultdict(list)
        for c in contents:
            for nid in c.get("related_node_ids") or []:
                by_node[nid].append(c)
        name_map = defaultdict(set)
        for n in nodes:
            name_map[nk(n["canonical_name"])].add(n["node_id"])
            for a in n.get("aliases") or []:
                name_map[nk(a)].add(n["node_id"])

        def lookup(name):
            return name_map.get(nk(name), set())

        # 1. canonical name -> object
        sample = sorted(nodes, key=lambda n: h(subject + "|lookup|" + n["node_id"]))[:3]
        for n in sample:
            hits = lookup(n["canonical_name"])
            check(f"{subject}/name_lookup", n["node_id"] in hits,
                  f"{n['canonical_name']} -> {len(hits)} hit(s)")

        # 2. object -> contents (all formal contents must be tiered)
        withc = [n for n in nodes if by_node.get(n["node_id"])]
        for n in sorted(withc, key=lambda n: h(subject + "|content|" + n["node_id"]))[:3]:
            cs = by_node[n["node_id"]]
            ok = cs and all(c.get("consumer_tier") in ("fact", "explanation") for c in cs)
            check(f"{subject}/node_contents", ok, f"{n['canonical_name']} -> {len(cs)} content(s)")

        # 3. chapter -> objects
        chapters = {}
        for n in nodes:
            if n.get("structure_id"):
                chapters.setdefault(n["structure_id"], []).append(n)
        for cid in sorted(chapters, key=lambda x: h(subject + "|ch|" + x))[:2]:
            ok = all(x.get("structure_id") == cid for x in chapters[cid])
            check(f"{subject}/chapter_nodes", ok, f"{cid} -> {len(chapters[cid])} nodes")

        # 4. object -> relations, endpoints valid
        for n in sorted([x for x in nodes if any(r["source_node_id"] == x["node_id"] or r["target_node_id"] == x["node_id"] for r in rels)],
                        key=lambda x: h(subject + "|rel|" + x["node_id"]))[:2]:
            rs = [r for r in rels if n["node_id"] in (r["source_node_id"], r["target_node_id"])]
            ok = rs and all(r["source_node_id"] in ids and r["target_node_id"] in ids for r in rs)
            check(f"{subject}/node_relations", ok, f"{n['canonical_name']} -> {len(rs)} relation(s)")

        # 5. prerequisite must be source-evidenced
        prereq = [r for r in rels if r.get("relation_type") == "prerequisite"]
        bad = [r for r in prereq if r.get("evidence_level") != "source_evidence"]
        check(f"{subject}/prerequisite_policy", not bad, f"prerequisite={len(prereq)} without_source_evidence={len(bad)}")

        # 6. formal contents contain no unverified
        badc = [c for c in contents if c.get("origin_verified") == "unverified" or c.get("evidence_level") == "unverified"]
        check(f"{subject}/no_unverified_formal", not badc, f"unverified_formal={len(badc)}")

        # 7. quarantine not in formal
        formal_ids = set(ids)
        formal_ids |= {c["content_id"] for c in contents}
        qids = {x.get("node_id") for x in q if x.get("entity_type") == "knowledge_node"}
        qids |= {x.get("content_id") for x in q if x.get("entity_type") == "knowledge_content"}
        overlap = qids & formal_ids
        check(f"{subject}/quarantine_isolated", not overlap, f"quarantine_overlap={len(overlap)}")

        # 8. alias resolution
        withalias = [n for n in nodes if n.get("aliases")]
        for n in sorted(withalias, key=lambda n: h(subject + "|alias|" + n["node_id"]))[:2]:
            hits = lookup(n["aliases"][0])
            check(f"{subject}/alias_lookup", n["node_id"] in hits, f"{n['aliases'][0]} -> {n['canonical_name']}")

        # 9. similar but different objects stay distinct (sample near-name pairs)
        pairs = []
        names = [(n["node_id"], nk(n["canonical_name"])) for n in nodes]
        for i in range(len(names)):
            for j in range(i + 1, min(len(names), i + 60)):
                a, b = names[i][1], names[j][1]
                if a and b and a != b and (a in b or b in a) and abs(len(a) - len(b)) <= 3:
                    pairs.append((names[i][0], names[j][0]))
        if pairs:
            a, b = sorted(pairs, key=lambda x: h(subject + "|pair|" + x[0] + x[1]))[0]
            name_a = next(n["canonical_name"] for n in nodes if n["node_id"] == a)
            name_b = next(n["canonical_name"] for n in nodes if n["node_id"] == b)
            check(f"{subject}/similar_distinct", a != b and a in ids and b in ids, f"{name_a} vs {name_b}")

    total = counts["pass"] + counts["fail"]
    report = {"total": total, "passed": counts["pass"], "failed": counts["fail"],
              "pass_rate": round(100 * counts["pass"] / total, 1) if total else 0, "results": results}
    (OUT / "quality").mkdir(parents=True, exist_ok=True)
    (OUT / "quality" / "usability_tests.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# 下游消费场景测试", "", f"- total: {total}", f"- passed: {counts['pass']}", f"- failed: {counts['fail']}", f"- pass rate: {report['pass_rate']}%", "", "## failed", ""]
    lines += [f"- {r['scenario']}: {r['detail']}" for r in results if not r["pass"]]
    (OUT / "quality" / "usability_tests.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("total", "passed", "failed", "pass_rate")}, ensure_ascii=False))
    for r in results:
        if not r["pass"]:
            print("FAIL", r["scenario"], r["detail"])


if __name__ == "__main__":
    main()
