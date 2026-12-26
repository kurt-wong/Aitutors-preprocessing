"""Minimal Preprocessing → Knowledge Foundation candidate production.

Reads a real Preprocessing Manifest and source line plane, builds the Question
Unit context (including Composite/material line references), asks the MIMO-only
model for knowledge associations, validates verbatim evidence against those
lines, and emits QCore-ready candidate records. It does not write QCore or
change Question boundaries/Manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(r"D:\Project\AITutors")
KF = ROOT / "Preprocessing" / "knowledge_foundation" / "v0.1_usable"
CATALOG = ROOT / "DeepTutor" / "data" / "user" / "settings" / "model_catalog.json"
MODEL = "mimo-v2.6-flash"
PROMPT_VERSION = "preproc-km-candidate-v1"


def load_nodes():
    by_subject = {}
    for path in sorted((KF / "knowledge_nodes").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            n = json.loads(line)
            by_subject.setdefault(n.get("subject", ""), []).append(
                {"node_id": n["node_id"], "canonical_name": n.get("canonical_name", ""), "aliases": n.get("aliases") or [], "status": n.get("status")}
            )
    return by_subject


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def retrieve(text: str, nodes: list[dict], limit: int = 15) -> list[dict]:
    normalized = _norm(text)
    scored = []
    for node in nodes:
        best = 0.0
        for name in [node["canonical_name"], *node["aliases"]]:
            key = _norm(str(name))
            if len(key) < 2 or key in {"数学", "物理", "化学", "生物", "英语", "语文", "历史", "地理", "政治"}:
                continue
            if key in normalized:
                best = max(best, (6.0 if name == node["canonical_name"] else 3.0) + min(len(key), 10) / 4)
        if best:
            scored.append((best, node))
    scored.sort(key=lambda item: (-item[0], item[1]["canonical_name"], item[1]["node_id"]))
    return [node for _, node in scored[:limit]]


def _mimo_messages(unit: dict, lines: list[str], candidates: list[dict], source_name: str) -> list[dict]:
    def line_text(lo, hi):
        return "\n".join(f"[L{i}] {lines[i - 1]}" for i in range(max(1, lo), min(len(lines), hi) + 1))
    ctx = {
        "unit_id": unit.get("unit_id"),
        "unit_type": unit.get("unit_type"),
        "question_numbers": unit.get("question_numbers"),
        "stem": line_text(*(unit.get("stem_lines") or [1, len(lines)])),
        "options": [line_text(o.get("start_line", 1), o.get("end_line", 1)) for o in unit.get("options") or []],
        "answers": [a.get("value_text", "") for a in unit.get("answers") or []],
        "answer_evidence": line_text(*(unit.get("answer_evidence", {}).get("lines") or [1, 1])),
        "source": source_name,
    }
    system = (
        "你是中国高中题目知识点标注器。只能从候选 Knowledge Foundation 节点中选择 node_id，禁止编造。"
        "一道题可以有一个 primary、若干 secondary、若干 supporting；正式结果必须恰好一个 primary。"
        "若模型建议多个 primary，保留最高置信度者作为 primary，其余必须依据语义改为 secondary/supporting 或丢弃。"
        "每个关联必须给出逐字来自所给题目的 evidence_quote 与 reason；不得将背景词当考查点。"
        "只输出 JSON：{\"mappings\":[{\"node_id\":\"...\",\"role\":\"primary|secondary|supporting\",\"confidence\":0.0,\"evidence_quote\":\"...\",\"reason\":\"...\"}],\"no_match_reason\":\"\"}"
    )
    user = {"unit_context": ctx, "candidate_nodes": [{"node_id": n["node_id"], "canonical_name": n["canonical_name"], "status": n.get("status")} for n in candidates]}
    return [{"role": "system", "content": system}, {"role": "user", "content": json.dumps(user, ensure_ascii=False)}]


def call_mimo(messages: list[dict], max_tokens: int = 3000) -> str:
    catalog = json.loads(CATALOG.read_text(encoding="utf-8-sig"))
    conns = [c for c in catalog.get("connections", []) if c.get("provider") == "xiaomi_mimo"]
    if len(conns) != 1 or not conns[0].get("api_key"):
        raise RuntimeError("exactly one configured MIMO connection is required")
    conn = conns[0]
    base = (conn.get("base_url") or "https://api.xiaomimimo.com/v1").rstrip("/")
    payload = {"model": MODEL, "messages": messages, "max_tokens": max_tokens, "temperature": 0}
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers={"Authorization": "Bearer " + conn["api_key"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as response:
        body = json.loads(response.read().decode("utf-8"))
    returned = str(body.get("model") or "")
    if not returned.startswith("mimo"):
        raise RuntimeError(f"unexpected model: {returned!r}")
    return str((body.get("choices") or [{}])[0].get("message", {}).get("content") or "")


def produce(manifest_path: Path, source_path: Path, unit_id: str, *, question_id: str = "", revision_id: str = "", output: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    lines = source_path.read_text(encoding="utf-8").splitlines()
    unit = next((u for u in manifest.get("units") or [] if u.get("unit_id") == unit_id), None)
    if unit is None:
        raise ValueError(f"unit not found: {unit_id}")
    subject = str(manifest.get("subject") or "")
    nodes = load_nodes().get(subject, [])
    ranges = list(unit.get("stem_lines") or []) + [o.get("start_line", 0) for o in unit.get("options") or []] + [a.get("end_line", 0) for a in (unit.get("answers") or [])]
    # Use the formal unit's own line ranges only; never pull another question.
    line_nos = []
    for lo, hi in [(unit.get("stem_lines") or [1, 1]), *[ (o.get("start_line", 1), o.get("end_line", 1)) for o in unit.get("options") or [] ], (unit.get("answer_evidence", {}).get("lines") or [1, 1])]:
        line_nos.extend(range(max(1, lo), min(len(lines), hi) + 1))
    line_nos = sorted(set(line_nos))
    question_text = "\n".join(lines[i - 1] for i in line_nos)
    candidates = retrieve(question_text, nodes)
    if not candidates:
        return {"unit_id": unit_id, "question_id": question_id, "revision_id": revision_id, "status": "needs_review", "mappings": [], "reason": "NO_CANDIDATE_NODES"}
    content = call_mimo(_mimo_messages(unit, lines, candidates, source_path.name))
    start = content.find("{")
    if start < 0:
        raise ValueError("model returned no JSON object")
    try:
        parsed, _end = json.JSONDecoder().raw_decode(content[start:])
    except json.JSONDecodeError:
        parsed = json.loads(content[start: content.rfind("}") + 1])
    raw = []
    for item in parsed.get("mappings") or []:
        raw_quote = str(item.get("evidence_quote") or "")
        locator = re.match(r"^\[L(\d{1,6})\]\s*", raw_quote)
        quote = raw_quote[locator.end():] if locator else raw_quote
        evidence_locator = f"L{locator.group(1)}" if locator else ""
        role = str(item.get("role") or "")
        if role not in {"primary", "secondary", "supporting"} or not quote:
            raise ValueError("invalid candidate role/evidence")
        present = quote in question_text
        verification_method = "verbatim_substring"
        if not present:
            compact_quote = re.sub(r"\s+", "", quote)
            present = bool(compact_quote) and compact_quote in re.sub(r"\s+", "", question_text)
            verification_method = "whitespace_normalized_substring"
        raw.append({
            "question_id": question_id, "unit_id": unit_id, "source_manifest": str(manifest_path),
            "source_file": str(source_path), "source_line_numbers": line_nos,
            "knowledge_node_id": item.get("node_id"), "mapping_role": role,
            "confidence": float(item.get("confidence") or 0), "confidence_source": "model_self_report",
            "evidence_quote": quote, "evidence_verified": present,
            "evidence_locator": evidence_locator, "raw_evidence_quote": raw_quote,
            "evidence_verification_method": verification_method,
            "reason": item.get("reason", ""),
            "model": MODEL, "prompt_version": PROMPT_VERSION,
            "rule_version": "owner-rules-03", "created_at": time.time(),
        })
    # Deterministic unique-primary selection; no multi-primary exception.
    primaries = sorted([r for r in raw if r["mapping_role"] == "primary"], key=lambda r: (-(r["confidence"] or 0), r["knowledge_node_id"]))
    if primaries:
        chosen = primaries[0]
        chosen["primary_selection"] = "deterministic_confidence_node_id"
        for other in primaries[1:]:
            other["mapping_role"] = "secondary"
            other["primary_selection"] = "demoted_to_secondary_by_owner_rule"
    if not any(r["mapping_role"] == "primary" for r in raw):
        # Keep candidate reviewable; do not invent a primary.
        status = "needs_review"
    else:
        status = "needs_review"  # candidate output; QCore auto-confirm is a separate quality step
    result = {
        "schema": "preprocessing-knowledge-candidate/1", "unit_id": unit_id,
        "question_id": question_id, "revision_id": revision_id, "manifest": str(manifest_path), "source_file": str(source_path),
        "source_line_numbers": line_nos, "subject": subject,
        "status": status, "mappings": raw,
        "input_sha256": hashlib.sha256(question_text.encode("utf-8")).hexdigest(),
        "model": MODEL, "prompt_version": PROMPT_VERSION,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--unit-id", required=True)
    ap.add_argument("--question-id", default="")
    ap.add_argument("--revision-id", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    r = produce(Path(a.manifest), Path(a.source), a.unit_id, question_id=a.question_id, revision_id=a.revision_id, output=Path(a.out))
    print(json.dumps({"status": r["status"], "unit_id": r["unit_id"], "mappings": len(r["mappings"]), "out": a.out}, ensure_ascii=False))
