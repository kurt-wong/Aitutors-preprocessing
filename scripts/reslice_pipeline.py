r"""LLM 重切流水线（试点版）。

流程：
  源 md（Ocr-markdown\{grade}\{subject}\，非 v6）
  → 行号化（[L0001] 前缀，供 LLM 受控引用，不转录正文）
  → LLM（正式 MIMO V2.6 PRO = mimo-v2.6-pro，见 llm_provider）按确认规则输出 semantic_units（仅行号引用+角色声明）
  → 确定性校验（行区间合法、题号覆盖、答案存在、composite 材料齐全）
  → 双格式产出：
      ① manifest JSON（V3 semantic_units 形态，无正文，供 Resolver/入库）
      ② 切片 md（题干区/答案区/详解区 展示形态，程序从行区间确定性提取正文）

规则（与用户确认）：
  R1 完整题=题干+选项+配图/表格+答案（详解可选）
  R2 共享前置材料=>整合为一道综合题（composite）
  R3 答案区跟随综合题，逐小题答案齐全；评分标准并入答案区
  R4 子题逐题齐全；R5 表格保留；R6 图片保留；R7 作文算完整题
  R9 卷面指令（本大题共X小题/答题卡提示）不入库

用法：
  python reslice_pipeline.py --pilot          # 跑 reslice_pilot_files.json
  python reslice_pipeline.py --file <src.md>  # 单文件
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prereview_check import (parse_answer_tables, parse_range_answers,  # noqa: E402
                             parse_inline_answers, normalize_qnum)
import llm_provider  # noqa: E402
import answer_binding  # noqa: E402  (R-02: 答案值源文绑定,见 answer_binding 模块)
import json_evidence_map  # noqa: E402  (G2-A 方案 A: 确定性 MD↔OCR-JSON 证据映射)
import json_struct_verify  # noqa: E402  (G2-A 方案 A: 生成后强制双源验证门禁)
import ocr_layout  # noqa: E402  (QCORE-OCR-EXTRACTION-FIDELITY-01: 版面/图位证据)

# ROOT 不再硬编码开发机绝对路径(H-01):RESLICE_ROOT 环境变量可覆盖,
# 默认取本仓库根(scripts/ 的上一级)——任何 checkout 在任意机器上都成立。
ROOT = Path(os.environ.get("RESLICE_ROOT") or Path(__file__).resolve().parents[1])
CFG_PATH = llm_provider.legacy_config_path(ROOT)   # legacy fallback; formal uses env vars
OUT_ROOT = ROOT / "Ocr-markdown/resliced-pilot"
SRC_ROOT = ROOT / "Ocr-markdown"

# Formal MIMO V2.6 PRO (verified via /v1/models).
# mimo-x-pro-preview is LEGACY TEST MODEL CONFIG (live API rejects it).
DEFAULT_MODEL = llm_provider.MIMO_V26_PRO_MODEL

# P2: 可接受的学科值域（复用语料目录层级既有值，不另造分类体系）。
# 理综/文综是综合科目，不是单一学科，不入白名单。
VALID_SUBJECTS = frozenset({
    "化学", "历史", "地理", "政治", "数学", "物理", "生物", "英语", "语文",
})


class GenerationGateError(RuntimeError):
    """E-1（Owner 2026-11-15 裁决）：JSON 双源门禁 FAIL —— 阻断正式 Manifest
    生成。失败卷不得进入 G2-B 输入清单；诊断以 *.gate_failure.json 留痕。"""


def _redact(text: str) -> str:
    """Strip API keys / bearer tokens from any string before logging."""
    text = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]{8,}", "Bearer [REDACTED]", text)
    text = re.sub(r"sk-[A-Za-z0-9]{8,}", "sk-[REDACTED]", text)
    text = re.sub(r"['\"]api_key['\"]:\s*['\"][^'\"]+['\"]", "'api_key': '[REDACTED]'", text)
    return text


def load_cfg():
    """Resolve LLM config (lazy). Formal path is llm_provider.resolve; fail-closed if missing."""
    return llm_provider.resolve(ROOT)


# Option label detection (source-grounded, no fabrication).
# Lookbehind is Latin-only: tight-packed geography form `A.①②B. ①④C. ②③D. ③④`
# has enclosed digits ①② immediately before B/C/D — those are Unicode word
# chars and would block `(?<![\w])`. We only need to reject Latin identifiers
# (e.g. `DAB.` / `x+y`), not CJK/enclosed-digit neighbours.
# Separators include fullwidth comma/period: real corpus `C. 水土流失 D，物种减少`
# (geography U44-46) — missing `，` made first-D land on the next question.
_OPT_LABEL_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Ha-h])\s*[.．、:，。)）]")
# P1.4-B Rule B — digit-glued label (`2D.`). Lookbehind on clean form rejects this
# because `2` is alnum. Scope: options_lines only + sequential gate (see _detect).
# Uppercase + period-like separator only: `2D.` yes; `2a)` / `2\cos` no.
_OPT_DIGIT_GLUE_RE = re.compile(r"(?<![A-Za-z0-9_])(\d)([A-H])\s*[.．、]")
# P1.4-B Rule C — missing separator at line start (`D 麦哲伦`). Not mid-sentence
# `B 是 1945年…` (that continues with 是/了/在/有 — blocked below). Sequential gate applies.
_OPT_SPACE_SEP_RE = re.compile(r"^(?:[ \u00a0]*)([A-Ha-h])[ \u00a0]{1,3}(?=[\u4e00-\u9fff])")
# Rule C rejectors: ordinary prose after the letter (NOT option content).
_SPACE_SEP_PROSE = re.compile(r"^[ \u00a0]*[A-Ha-h][ \u00a0]+(?:是|有|在|了|和|与|或|被|把|对|从|到|为|要|会|能|可|这|那|其|其中|其中|年|月|日)")

# Choice types that require options evidence (same set as V3 annotation_adapter).
_CHOICE_TYPES = frozenset({"single_choice", "multiple_choice", "true_false"})


def _text_at(lines, line_no):
    raw = lines[line_no - 1]
    return raw if isinstance(raw, str) else str(raw)


def _looks_option_like_content(text: str) -> bool:
    """Rule A trailing-content filter. Reject HTML/stems/markers; accept option bodies."""
    t = text.strip()
    if not t or len(t) < 4:
        return False
    if t.startswith("<") or t.startswith("#") or t.startswith("---"):
        return False
    if re.match(r"^\d+\s*[.．、\\]", t):
        return False
    if _OPT_LABEL_RE.search(t) or _OPT_DIGIT_GLUE_RE.search(t):
        return False
    return True


def _next_seq_letter(seen: set[str]) -> str | None:
    """Next sequential option letter after the highest seen (A..H)."""
    if not seen:
        return "A"
    ords = sorted(ord(c) for c in seen if "A" <= c <= "H")
    if not ords:
        return "A"
    nxt = ords[-1] + 1
    if nxt > ord("H"):
        return None
    return chr(nxt)


def _detect_option_labels(lines, start, end):
    """Detect option label markers in source lines [start, end] (1-based).

    Returns list of (label, start_line, end_line) in source order.
    Only labels that actually appear as markers in the source text are returned.

    P1.4-B source-local deterministic compatibility (NO answer evidence):
      clean     — existing `_OPT_LABEL_RE` (unchanged semantics)
      Rule B    — digit-glued `2D.` → label D (sequential gate)
      Rule C    — line-start `D 麦哲伦` (sequential gate + prose rejector)
      Rule A    — trailing unlabeled option content → next sequential label
    All damage rules are gated on `options_lines` by the caller range [start, end].
    """
    labels = []  # list of (label, start_line, end_line) in source order
    seen = set()
    last_line = start - 1

    # Pass 1: clean labels.
    # Mid-line labels need non-whitespace content between them and the previous
    # label match on the same line. Rejects letter-form body text that only
    # looks like a label: `C. F、Mg` (F is option-C content), `B. H: O: H`
    # (H is electron-dot content). Line-start labels are unaffected.
    for line_no in range(start, min(end + 1, len(lines) + 1)):
        text = _text_at(lines, line_no)
        prev_end = None
        for m in _OPT_LABEL_RE.finditer(text):
            lab = m.group(1).upper()
            if prev_end is not None and not text[prev_end:m.start()].strip():
                # glued to previous label — body text, not a new option label
                prev_end = m.end()
                continue
            if lab not in seen:
                labels.append((lab, line_no, line_no))
                seen.add(lab)
                last_line = max(last_line, line_no)
            prev_end = m.end()

    # Pass 2: Rule B digit-glue (sequential: letter must be next after highest seen,
    # or fill an exact gap in A..max). Rejects `2\cos…` (no separator after letter)
    # and stray `2a)` outside sequential context.
    for line_no in range(start, min(end + 1, len(lines) + 1)):
        text = _text_at(lines, line_no)
        for m in _OPT_DIGIT_GLUE_RE.finditer(text):
            lab = m.group(2).upper()
            if lab in seen:
                continue
            nxt = _next_seq_letter(seen)
            if lab != nxt:
                continue
            # require option-like content after the separator (not more math glued)
            after = text[m.end():m.end() + 24]
            if after and after[0] in "0123456789\\^_{}":
                continue
            labels.append((lab, line_no, line_no))
            seen.add(lab)
            last_line = max(last_line, line_no)

    # Pass 3: Rule C space-sep (line-start only + prose rejector + sequential).
    for line_no in range(start, min(end + 1, len(lines) + 1)):
        text = _text_at(lines, line_no)
        if _SPACE_SEP_PROSE.search(text):
            continue
        for m in _OPT_SPACE_SEP_RE.finditer(text):
            lab = m.group(1).upper()
            if lab in seen:
                continue
            nxt = _next_seq_letter(seen)
            if lab != nxt:
                continue
            labels.append((lab, line_no, line_no))
            seen.add(lab)
            last_line = max(last_line, line_no)

    # Pass 4: Rule A — trailing unlabeled option content after last label line.
    for line_no in range(max(last_line + 1, start), min(end + 1, len(lines) + 1)):
        text = _text_at(lines, line_no)
        if not _looks_option_like_content(text):
            continue
        # content must not carry a clean/glue label token (those were pass 1-3)
        if _OPT_LABEL_RE.search(text) or _OPT_DIGIT_GLUE_RE.search(text):
            continue
        # Rule C prose (`B 是 1945…`) is NOT option content — do not trailing-bind it
        if _SPACE_SEP_PROSE.search(text):
            continue
        if _OPT_SPACE_SEP_RE.search(text):
            continue
        # Full A-D already located → trailing unlabeled content is a line-wrap
        # continuation of the last option (e.g. Q20 D「涉及了氧」+「还原反应」),
        # not a new label E. Keeps body/continuation text with its option.
        if {"A", "B", "C", "D"} <= seen and labels:
            lab, s0, _e0 = labels[-1]
            labels[-1] = (lab, s0, line_no)
            last_line = line_no
            continue
        lab = _next_seq_letter(seen)
        if lab is None:
            break
        labels.append((lab, line_no, line_no))
        seen.add(lab)
        last_line = line_no

    # stable source order
    labels.sort(key=lambda x: (x[1], x[2], x[0]))
    return labels


def _expand_option_spans(man, lines):
    """Expand options_lines range into per-option label spans.

    Adds `options: [{label, start_line, end_line}]` to units that have
    options_lines but no per-option data. Source-grounded: labels are detected
    from actual markers in the source text, not fabricated.
    """
    notes = []
    for u in man.get("units", []):
        if not u.get("options_lines"):
            continue
        opts = u.get("options_lines")
        if not isinstance(opts, (list, tuple)) or len(opts) != 2:
            continue
        start, end = int(opts[0]), int(opts[1])
        if start < 1 or end > len(lines) or start > end:
            continue
        spans = _detect_option_labels(lines, start, end)
        existing = u.get("options") or []
        existing_labs = {o.get("label") for o in existing if isinstance(o, dict)}
        if not existing:
            if spans:
                u["options"] = [{"label": lab, "start_line": s, "end_line": e}
                                for lab, s, e in spans]
            else:
                notes.append(
                    f"{u.get('unit_id')}: options_lines=[{start},{end}] but no labels detected"
                )
            continue
        # P1.4-B: fill MISSING labels on partial option lists (Q23/Q4/Q29).
        # Never drop/reorder Producer-declared labels; never invent content.
        # EXCEPTION (主线 A1): phantom labels that source detection rejects
        # (`C. F、Mg`→F, `B. H: O: H`→H, trailing continuation→E) are pruned
        # when detection yields a contiguous A..N run. The detected run is the
        # source-grounded truth; the extra letter is letter-form body text.
        det_labs = [lab for lab, _, _ in spans]
        seq_ok = det_labs == [chr(ord("A") + i) for i in range(len(det_labs))]
        # Only prune when detection found a full A-D (or longer) contiguous run.
        # A shorter run (A,B,C) cannot prove a declared D is phantom.
        if seq_ok and len(det_labs) >= 4 and existing_labs - set(det_labs):
            phantom = sorted(existing_labs - set(det_labs))
            u["options"] = [
                {"label": lab, "start_line": s, "end_line": e}
                for lab, s, e in spans
            ]
            notes.append(
                f"{u.get('unit_id')}: pruned phantom option labels {phantom} "
                f"(not source markers); kept {det_labs}"
            )
            continue
        added = []
        for lab, s, e in spans:
            if lab in existing_labs:
                continue
            existing.append({"label": lab, "start_line": s, "end_line": e})
            existing_labs.add(lab)
            added.append(lab)
        if added:
            # keep source order by start_line then label
            existing.sort(key=lambda o: (int(o.get("start_line") or 0), str(o.get("label") or "")))
            u["options"] = existing
            notes.append(
                f"{u.get('unit_id')}: recovered option labels {added} "
                f"from source-local structure within options_lines=[{start},{end}]"
            )
    return notes


def _expand_composite_option_spans(man, lines):
    """Declare per-option spans for choice-type composite units from source text.

    Composite prompt schema historically omitted options_lines/options even when
    the questions region contains A/B/C/D markers (geography shared-stimulus
    choice blocks). V3 maps the unit 1:1 onto a single sub whose content.options
    is fed from ManifestUnit.options — without those declarations IR hits
    `options missing for choice type` despite real source evidence.

    Detection is the same source-grounded `_detect_option_labels` used for
    standalone options_lines expansion: only labels that actually appear as
    markers in the declared region are recorded. Range preference:
      1. options_lines (if the LLM declared it)
      2. questions_lines (composite body that carries the option markers)

    Multi-question composites (question_numbers = [1,2]): first occurrence of
    each label is kept — that is the options of question_numbers[0], which is
    the question the single sub represents. No sub-question decomposition is
    invented here.
    """
    notes = []
    for u in man.get("units", []):
        if u.get("unit_type") != "composite_question":
            continue
        if u.get("options") or u.get("options_lines"):
            continue
        if u.get("original_question_type") not in _CHOICE_TYPES:
            continue
        rg = u.get("questions_lines")
        if not isinstance(rg, (list, tuple)) or len(rg) != 2:
            continue
        start, end = int(rg[0]), int(rg[1])
        if start < 1 or end > len(lines) or start > end:
            continue
        spans = _detect_option_labels(lines, start, end)
        if spans:
            u["options"] = [{"label": lab, "start_line": s, "end_line": e}
                            for lab, s, e in spans]
            notes.append(
                f"{u.get('unit_id')}: composite options declared from questions_lines="
                f"[{start},{end}] labels={[lab for lab, _, _ in spans]}"
            )
    return notes


# PHY Q16 shape: `<div><img …></div>` then bare `<div>A</div>` (letter only).
# Labels are literally in the source; the preceding image is the option body.
_IMG_LETTER_DIV_RE = re.compile(
    r"<div[^>]*>\s*([A-Ha-h])\s*</div>", re.I
)
_IMG_TAG_RE = re.compile(r"<img\b", re.I)


def _expand_image_letter_option_spans(man, lines):
    """Declare options for image+letter units (PHY Q16) from source labels.

    Only fires when the unit is choice-type, has no options declared, and its
    stem range contains a sequential A..D set of bare HTML letter labels each
    preceded by an `<img>` row. Splits stem so the option region is no longer
    swallowed into the stem. Never invents labels that are not in the source.
    """
    notes = []
    for u in man.get("units", []):
        if u.get("options") or u.get("options_lines"):
            continue
        if u.get("original_question_type") not in _CHOICE_TYPES:
            continue
        rg = u.get("stem_lines")
        if not isinstance(rg, (list, tuple)) or len(rg) != 2:
            continue
        s0, s1 = int(rg[0]), int(rg[1])
        if s0 < 1 or s1 > len(lines) or s0 > s1:
            continue
        # collect bare letter labels + their preceding image rows in stem range
        hits = []  # (label, img_line, label_line)
        last_img = None
        for line_no in range(s0, s1 + 1):
            text = lines[line_no - 1]
            if _IMG_TAG_RE.search(text):
                last_img = line_no
                continue
            m = _IMG_LETTER_DIV_RE.search(text)
            if m:
                lab = m.group(1).upper()
                if last_img is not None:
                    hits.append((lab, last_img, line_no))
                    last_img = None
        if len(hits) < 2:
            continue
        labs = [h[0] for h in hits]
        # require a clean sequential A.. set (A,B,C,D or A,B,C…)
        expect = [chr(ord("A") + i) for i in range(len(labs))]
        if labs != expect:
            continue
        u["options"] = [
            {"label": lab, "start_line": img, "end_line": lab_ln}
            for lab, img, lab_ln in hits
        ]
        u["options_lines"] = [hits[0][1], hits[-1][2]]
        # stem keeps only the text before the first option image
        first_img = hits[0][1]
        if first_img > s0:
            u["stem_lines"] = [s0, first_img - 1]
        else:
            u["stem_lines"] = None
        notes.append(
            f"{u.get('unit_id')}: image-letter options declared "
            f"labels={labs} spans="
            f"{[(lab, img, ln) for lab, img, ln in hits]}"
        )
    return notes


def _expand_orphan_table_into_stem(man, lines):
    """Pull a stem-referenced table that fell outside stem_lines back into stem.

    BIO Q30 shape: stem says 「下表…」 but the following `<table>` row was left
    out of stem_lines. Source-grounded: the stem text references a table and a
    table block sits before the next unit's start. Never touches option labels.
    """
    notes = []
    unit_starts = []
    for u in man.get("units", []):
        rg = u.get("stem_lines")
        if isinstance(rg, (list, tuple)) and len(rg) == 2:
            unit_starts.append((u, int(rg[0]), int(rg[1])))
    unit_starts.sort(key=lambda x: x[1])
    for idx, (u, s0, s1) in enumerate(unit_starts):
        if u.get("options") and u.get("options_lines"):
            continue
        if u.get("original_question_type") not in _CHOICE_TYPES:
            continue
        stem_text = "\n".join(lines[s0 - 1:s1])
        if not re.search(r"下表|如表|见表|下图.*表", stem_text):
            continue
        # next unit start bounds the look-ahead
        nxt_start = unit_starts[idx + 1][1] if idx + 1 < len(unit_starts) else len(lines) + 1
        table_end = None
        for line_no in range(s1 + 1, min(nxt_start, len(lines) + 1)):
            if "<table" in lines[line_no - 1]:
                # single-line table or table start; extend to </table> if needed
                if "</table>" in lines[line_no - 1]:
                    table_end = line_no
                else:
                    for line_no2 in range(line_no, min(nxt_start, len(lines) + 1)):
                        if "</table>" in lines[line_no2 - 1]:
                            table_end = line_no2
                            break
                break
            t = lines[line_no - 1].strip()
            if t and not t.startswith("<!--"):
                break  # non-blank non-table before the table — stop
        if table_end is None:
            continue
        u["stem_lines"] = [s0, table_end]
        notes.append(
            f"{u.get('unit_id')}: stem expanded to include referenced table "
            f"L{s1 + 1}-{table_end}"
        )
    return notes


def _unique_choice_marker(text: str) -> str | None:
    """唯一、明文的答案结论字母（故选：D / 答案：B）；否则 None。

    与 V3 grammar._extract_unique_choice_marker 同语义：多标记/缺失/冲突
    一律不抽取。只读源文，不推断。
    """
    hits = _answer_conclusion_hits(text)
    letters = [v for _, v in hits if re.fullmatch(r"[A-D]", v)]
    if len(set(letters)) == 1 and letters and len(letters) == len(hits):
        return letters[0]
    return None


# 结论标记后的填空/简答明文值：故答案为：X / 答案为X / 答案：X
# 不匹配「得到答案」这类叙述，也不匹配「故选项A正确」。
_ANSWER_VALUE_RE = re.compile(
    r"(?:故)?答案(?:为|是)\s*[：:]?\s*(\S.*?)\s*[。．.]?\s*$"
    r"|答案\s*[：:]\s*(\S.*?)\s*[。．.]?\s*$"
)
# 选项结论字母（故选：D / 答案：B），与 _ANSWER_VALUE_RE 并行收集
_ANSWER_LETTER_RE = re.compile(
    r"故选\s*[：:]?\s*([A-Da-d])"
    r"|(?:故)?答案(?:为|是)?\s*[：:]\s*([A-Da-d])(?![A-Za-z0-9])"
)


def _answer_conclusion_hits(text: str) -> list[tuple[str, str]]:
    """收集行内全部答案结论（kind, value）。kind ∈ {letter, value}。

    同行多个标记会全部返回，由调用方做唯一性/冲突判定——绝不静默挑一个。
    """
    if not text:
        return []
    hits: list[tuple[str, str]] = []
    for m in _ANSWER_LETTER_RE.finditer(text):
        val = (m.group(1) or m.group(2) or "").upper()
        if val:
            hits.append(("letter", val))
    for m in _ANSWER_VALUE_RE.finditer(text):
        raw = (m.group(1) or m.group(2) or "").strip()
        raw = raw.rstrip("。．.，,、；;").strip()
        if not raw:
            continue
        # 已作为字母结论计入的短 token 不重复记为 value
        if re.fullmatch(r"[A-Da-d]", raw):
            continue
        hits.append(("value", raw))
    return hits


def _unique_answer_conclusion(text: str) -> str | None:
    """行内唯一答案结论值；同行冲突/无标记 → None。"""
    hits = _answer_conclusion_hits(text)
    if not hits:
        return None
    vals = {v for _, v in hits}
    if len(vals) == 1 and len(hits) == 1:
        return hits[0][1]
    # 同行多标记：即使值相同也不迁移（T18 冲突边界：不得只挑一个干净标记）
    return None


# 小问标记：仅认 （Ⅰ）（Ⅱ）/ 行首（1）（2）。
# 不得匹配：数学式 f(1)/g(x)；也不得匹配命题序号 ①②③④（Q16/17/22 单选
# 解析里用①②判断命题真伪，不是多问）。
_PART_MARKER_RE = re.compile(
    r"[（(]\s*(?:[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]|[IVX]{1,4})\s*[）)]"
    r"|^[（(]\s*\d{1,2}\s*[）)]",
    re.MULTILINE,
)


# T81 非答案占位语：源卷答案位只指向解析/声明无答案，不构成可发布答案。
# 仅描述「值本身是不是答案内容」，不改写源文、不发明新状态。
_PLACEHOLDER_PHRASES = (
    "答案见解析", "答案见详解", "答案见上文", "答案见下文", "答案见图", "答案见答案",
    "图像见解析", "图见解析", "见解析图", "证明见解析", "过程见解析", "理由见解析",
    "详见解析", "详见详解",
    "见解析", "见详解", "见答案", "见上文", "见下文", "无答案", "答案略",
)
_PLACEHOLDER_WHOLE = {"略", "无", "同上", "答案略", "无答案"}
_PLACEHOLDER_RESIDUE_JUNK = re.compile(
    r"[（(\[【]?[0-9０-９一二三四五六七八九十ⅠⅡⅢⅣⅤⅥ①②③④⑤⑥⑦⑧⑨⑩]+[）)\]】]?"
    r"|[。．\.、，,；;：:！!？\?…—－\-]"
)


def _answer_value_placeholder_class(val: str) -> str:
    """非答案占位语分类：none | pure | partial。

    - pure：整段值只是占位语（答案见解析 / 无答案 / 略 …）→ 无答案内容；
    - partial：含占位语且另有真实内容（（1）见解析；（2）X）→ 覆盖不完整；
    - none：无占位语，交由原完整性判据。
    禁止把 pure/partial 声明为 full（T20-BF「未知≠完整」）。
    """
    raw = (val or "").strip()
    if not raw:
        return "none"
    compact = re.sub(r"\s+", "", raw)
    core = compact.rstrip("。．.、，,；;：:！!？?…")
    if core in _PLACEHOLDER_WHOLE:
        return "pure"
    residue = compact
    hit = False
    for p in sorted(_PLACEHOLDER_PHRASES, key=len, reverse=True):
        if p in residue:
            hit = True
            residue = residue.replace(p, "")
    if not hit:
        return "none"
    residue = _PLACEHOLDER_RESIDUE_JUNK.sub("", residue)
    # 去掉粘连在占位语旁的承词（理由/图像 等已在短语表内）
    residue = residue.strip("，,、；;：:的")
    return "pure" if not residue else "partial"


def _looks_incomplete_multipart(block: str) -> bool:
    """解析块含 ≥2 个小问标记时，单值结论不得代表整题答案。

    T16 Q26/28/29：（Ⅰ）（Ⅱ）多问 + 文末一个 故答案为，只覆盖其中一小问。
    """
    if not block:
        return False
    marks = _PART_MARKER_RE.findall(block)
    distinct = set(m.strip() for m in marks)
    return len(distinct) >= 2


def _answer_completeness_from_evidence(u: dict, lines: list) -> str:
    """T20-BF：整段答案完整性规则推导值（full|partial|unknown）。

    注意（B3-4R 语义校准）：这是本函数按证据规则推导出的值，不是 Producer
    权威声明。真实 Producer 产物 answer_completeness 出现率 0/5067；写入
    manifest 时属于「推导值」，下游 V3 不得当上游声明权威消费。

    语义（只描述答案范围是否完整覆盖本题答案内容，不判学科对错）：
      - full：有明文 answer_evidence.value + 源行，且非「多问却单值」、非占位语；
      - partial：可证实截断/遗漏，或多问块仅能抽出单值结论却当作整题答案，
        或值含非答案占位语且另有真实内容；
      - unknown：证据不足（仅有区间、启发式未命中、缺字段），或值只是占位语
        （答案见解析/无答案/略…）。
    禁止把「未触发启发式」或占位语直接写成 full。旧产物缺字段 → unknown（不伪造）。
    """
    ae = u.get("answer_evidence") if isinstance(u.get("answer_evidence"), dict) else {}
    val = (ae.get("value") or "").strip() if isinstance(ae, dict) else ""

    # PP-ANS-3（Owner 2026-11-22 裁决）：答案可以是图片/表格/结构式。
    # - 有 asset_ref 的槽位由 AssetSlot 表达，允许 full（资产完整即可）；
    # - 只写了“图片答案”之类占位语、且没有任何 asset_ref 的槽位，不得算 full。
    declared = [a for a in (u.get("answers") or []) if isinstance(a, dict)]
    if declared:
        text_only_placeholders = [
            a
            for a in declared
            if not a.get("asset_ref")
            and _ANSWER_PLACEHOLDER_RE.search((a.get("value_text") or "").strip())
            and len((a.get("value_text") or "").strip()) <= 20
        ]
        has_asset_answer = any(a.get("asset_ref") for a in declared)
        if text_only_placeholders and not has_asset_answer:
            return "partial"
    # T81：占位语不得声明 full。pure=无答案内容→unknown；partial=覆盖不完整→partial。
    # 仍以源文值本身为准，不改写答案字符串、不触碰 Gate。
    ph = _answer_value_placeholder_class(val)
    if ph == "pure":
        return "unknown"
    if ph == "partial":
        return "partial"
    ae_lines = ae.get("lines") if isinstance(ae, dict) else None
    al = u.get("answer_lines")
    block = ""
    a0 = a1 = None
    rng = al if isinstance(al, (list, tuple)) and len(al) == 2 else ae_lines
    if isinstance(rng, (list, tuple)) and len(rng) == 2:
        try:
            a0, a1 = int(rng[0]), int(rng[1])
            if 1 <= a0 <= a1 <= len(lines):
                block = "\n".join(lines[a0 - 1 : a1])
        except (TypeError, ValueError):
            a0 = a1 = None

    # 可证实截断
    if block:
        if block.count("$") % 2 == 1:
            return "partial"
        if re.search(r"\\frac\{[^}]*$", block.strip()):
            return "partial"

    # ---- PP-ANS-2：逐槽落地证据规则（2026-11-21） ----------------------
    # 旧规则只认 answer_evidence.value 单值；多小问/散文答案因此长期落成
    # unknown，即使每个答案槽都已 resolved 且值能在源文答案区/解析区逐字定位。
    # 新规则不改写任何值，只做「声明槽位是否全部有源可查」的判定：
    #   full    = 全部槽 resolved + 值非空非占位 + 每个值都能在源文定位
    #             + 槽位数覆盖小问数
    #   partial = 同上但槽位数不足（确有未覆盖小问）
    #   unknown = 存在 missing 槽且无任何可定位值（证据不足）
    grounded = _grounded_answer_verdict(u, lines)
    if grounded is not None:
        return grounded

    multipart = _looks_incomplete_multipart(block) if block else False

    if val and ae_lines and a0 is not None:
        # 值须落在源行内（源行内容一致性）
        val_in_src = val in block or val.replace(" ", "") in block.replace(" ", "")
        if multipart and len(val) <= 40 and "\n" not in val:
            # 多问 + 短单值：单值不能代表整题 → 明确不完整
            return "partial"
        if val_in_src and not multipart:
            return "full"
        if val_in_src and multipart:
            # 多问但声明了值且值在源行：仍不能确认覆盖全部小问
            return "unknown"
        return "unknown"

    if multipart:
        # 启发式命中多问却无安全单值 → 无法确认完整（不得写 full）
        return "unknown"

    if val and not ae_lines:
        # 有值无源行：来源不足
        return "unknown"

    if block and not val:
        # 仅有区间、无明文值：范围存在但完整性未证实
        return "unknown"

    return "unknown"


def _answer_anchor_norm(s: str) -> str:
    """答案落地比对的归一化：去空白与 LaTeX 包裹符，保留字符内容。"""
    s = re.sub(r"\s+", "", s or "")
    for ch in "$\\{}^_~":
        s = s.replace(ch, "")
    return s


_ANSWER_PLACEHOLDER_RE = re.compile(r"(图片答案|结构简式图片答案|答案图片|见解析|无答案|略)")


def _grounded_answer_verdict(u: dict, lines: list):
    """PP-ANS-2：按「每个声明答案槽是否在源文可定位」判定完整性。

    纯证据判定，不生成、不改写、不猜测：
      - 只用 manifest 已声明的 answers[].value_text 与源文行内容比对；
      - 图片答案（asset_ref）不参与文本定位，但计入槽位；
      - 值无法定位 → 不下结论（返回 None，落回旧规则），不当作 full。
    """
    answers = [a for a in (u.get("answers") or []) if isinstance(a, dict)]
    if not answers:
        return None
    norm_lines = [_answer_anchor_norm(x) for x in lines]
    hay_parts = []
    for key in ("answer_lines", "explanation_lines"):
        rng = u.get(key)
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            try:
                a0, a1 = int(rng[0]), int(rng[1])
            except (TypeError, ValueError):
                continue
            if 1 <= a0 <= a1 <= len(norm_lines):
                hay_parts.append("\n".join(norm_lines[a0 - 1 : a1]))
    # 无区间声明时退化为全文检索（仍要求逐字命中）
    hay = "\n".join(hay_parts) if hay_parts else "\n".join(norm_lines)

    resolved, missing, ungrounded, placeholder = 0, 0, [], []
    for a in answers:
        status = str(a.get("status") or "")
        if status == "missing":
            missing += 1
            continue
        if status != "resolved":
            return None
        resolved += 1
        val = (a.get("value_text") or "").strip()
        if a.get("asset_ref"):
            # 图片答案：源图已在 asset 层登记，此处不做文本定位
            continue
        if not val:
            ungrounded.append({"slot": a.get("slot_id"), "reason": "empty_value"})
            continue
        if _ANSWER_PLACEHOLDER_RE.search(val) and len(val) <= 20:
            placeholder.append({"slot": a.get("slot_id"), "value": val})
            continue
        if _answer_anchor_norm(val) not in hay:
            ungrounded.append({"slot": a.get("slot_id"), "value": val[:60]})
    if missing:
        return "unknown" if resolved == 0 else "partial"
    if placeholder:
        # 图片/结构式答案被写成文本占位语（“图片答案”…）时不得声明 full：
        # 契约尚不能表达图片答案，按 CONTRACT_EXPRESSION_GAP 走 pending。
        return "partial"
    if ungrounded:
        return None
    if resolved == 0:
        return None
    n_sub = len([s for s in (u.get("sub_questions") or []) if isinstance(s, dict)])
    if n_sub and resolved < n_sub:
        return "partial"
    return "full"


def _snapshot_llm_semantic_completeness(man):
    """TASK-QCC-ANSWER-SEMANTICS-1 轴S：LLM 语义完整性声明即时快照。

    prompt 4c 让 LLM 对每单元声明 answer_completeness（答案范围是否完整覆盖
    本题原卷答案内容/小问）——这是**语义判断**，与后续证据规则推导（轴E）是
    两类问题。必须在任何确定性 fixer（T19 setdefault 等）触碰该字段之前
    快照到独立字段，避免被推导值/默认值静默覆盖或污染归因。
    """
    n = 0
    for u in man.get("units", []):
        v = u.get("answer_completeness")
        if isinstance(v, str) and v.strip().lower() in ("full", "partial", "unknown"):
            u["answer_completeness_semantic"] = v.strip().lower()
            u["answer_completeness_semantic_source"] = "llm_declared"
            n += 1
    return n


def _assign_answer_completeness(man, lines):
    """为每个 unit 写入 answer_completeness（规则推导值，非 Producer 权威声明）。

    B3-4R：该值来自 _answer_completeness_from_evidence 的证据规则推导。
    不得以「T20-BF Producer 声明」名义写入；下游按推导值消费并自行区分
    与原始 answer_evidence 声明的权威层级。

    TASK-QCC-ANSWER-SEMANTICS-1：本函数只写轴E（证据推导）。轴S（LLM 语义
    声明）由 _snapshot_llm_semantic_completeness 在解析点快照到
    answer_completeness_semantic——两类判断分离，互不覆盖。
    """
    notes = []
    for u in man.get("units", []):
        uid = u.get("unit_id")
        prev = u.get("answer_completeness")
        comp = _answer_completeness_from_evidence(u, lines)
        u["answer_completeness"] = comp
        if prev != comp:
            notes.append(f"{uid}: answer_completeness={comp} (was {prev!r})")
    return notes


# T19 确定性 fill_in 形态（本轮已验证范围，超出 fail-closed）
_FILL_IN_INT_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_FILL_IN_ASSIGN_RE = re.compile(r"^[A-Za-zα-ω\\][A-Za-z0-9_α-ω\\{}^]*\s*=\s*\S+$")
_FILL_IN_LATEX_RE = re.compile(r"^\$.+\$$", re.S)
_FILL_IN_MULTIVAL_RE = re.compile(r"^\S+\s*或\s*\S+$")
_FILL_IN_INTERVAL_RE = re.compile(r"^\$\s*[\(\[].+[\)\]]\s*\$$", re.S)


def verify_fill_in_form(answer_text: str) -> bool:
    """T19：5 种已验证填空形态的确定性检查（非 grammar / 不开 auto）。

    形态：整数 | 赋值 x = -1 | LaTeX $...$ | 多值 1或2 | 区间 $(-1,0)$。
    仅表示形式合法；语义正确性与 source-span 一致性由调用方另验。
    超出范围 → False（fail-closed）。
    """
    t = (answer_text or "").strip()
    if not t or len(t) > 80:
        return False
    if _FILL_IN_INT_RE.match(t):
        return True
    if _FILL_IN_LATEX_RE.match(t) or _FILL_IN_INTERVAL_RE.match(t):
        return True
    if _FILL_IN_MULTIVAL_RE.match(t):
        return True
    if _FILL_IN_ASSIGN_RE.match(t):
        return True
    return False


def _normalize_inline_answer_evidence(man, lines):
    """确定性兜底（T17/T18）：解析块内唯一答案结论 → v2.7 inline_in_explanation 证据。

    首次生成错误：v2.1 LLM 把【分析】【解答】整块写入 answer_lines 且不输出
    answer_evidence，下游 V3 按 B3c-A 绑整块、grammar 拒非 token 形态。

    规则（仅源文证据，不绑定具体题号/卷名）：
      - answer_lines 区间内存在**唯一**结论（故选：D / 故答案为：1464 / 答案为 x=-1 等）：
          answer_evidence = {type:inline_in_explanation, lines:[结论行], value:明文值}
          answer_lines = null（v2.7 契约）
          解释正文归 explanation_lines（若未声明）
      - 无标记 / 同行或跨行冲突标记 / 已有 answer_evidence.value → 不动、不猜
    """
    notes = []
    n = len(lines)
    for u in man.get("units", []):
        uid = u.get("unit_id")
        ae = u.get("answer_evidence")
        if isinstance(ae, dict) and (ae.get("value") or ae.get("type") == "absent"):
            continue
        al = u.get("answer_lines")
        if not isinstance(al, (list, tuple)) or len(al) != 2:
            continue
        try:
            a0, a1 = int(al[0]), int(al[1])
        except (TypeError, ValueError):
            continue
        if a0 < 1 or a1 > n or a0 > a1:
            continue
        # T19: multi-part incompleteness guard. 解析块含 （Ⅰ）（Ⅱ）/①② 等
        # 多个小问标记时，单个 故答案为 不得当成整题答案（T16 Q26/28/29）。
        block = "\n".join(lines[a0 - 1 : a1])
        if _looks_incomplete_multipart(block):
            # T20-BF：结论显式落盘，不只靠跳过 + null 让下游猜。
            notes.append(
                f"{uid}: skip inline ae — incomplete multi-part "
                f"(part markers in answer_lines=[{a0},{a1}])"
            )
            u.setdefault("answer_completeness", "unknown")
            u["_multipart_guard"] = True
            continue
        # 跨行收集全部结论标记（同行冲突已在 _unique_answer_conclusion 处理）
        seen: list[tuple[int, str]] = []
        conflict = False
        for i in range(a0 - 1, a1):
            line = lines[i]
            hits = _answer_conclusion_hits(line)
            if not hits:
                continue
            line_val = _unique_answer_conclusion(line)
            if line_val is None:
                # 同行冲突或多标记 → 整段 fail-closed
                conflict = True
                break
            seen.append((i + 1, line_val))
        if conflict or not seen:
            continue
        vals = {v for _, v in seen}
        if len(vals) != 1:
            # 跨行冲突标记 → 不迁移
            continue
        marker_line, marker_val = seen[0]
        u["answer_evidence"] = {
            "type": "inline_in_explanation",
            "lines": [marker_line, marker_line],
            "value": marker_val,
            "shared": False,
        }
        u["answer_lines"] = None
        if not u.get("explanation_lines"):
            u["explanation_lines"] = [a0, a1]
        notes.append(
            f"{uid}: inline answer marker {marker_val!r} @L{marker_line} "
            f"→ answer_evidence (was answer_lines=[{a0},{a1}])"
        )
    return notes


def _parse_labeled_answer_table(block: str) -> dict[int, str]:
    """OCR 真实答案表：首列「题号/答案/分数」标签 + 数字行/字母行成对。

    与 prereview_check.parse_answer_tables 分离：后者是 F1 控制组基线契约，
    不得因标签表支持而改变。本函数仅供 answer_table 证据抽取。
    """
    mapping: dict[int, str] = {}
    labels = {"题号", "答案", "分数", "分值"}
    for tb in re.findall(r"<table[^>]*>(.*?)</table>", block, re.S):
        rows = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S):
            cells = [re.sub(r"<[^>]+>", "", c).strip()
                     for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            rows.append(cells)
        for i in range(len(rows) - 1):
            a, b = rows[i], rows[i + 1]
            if len(a) != len(b) or len(a) < 3:
                continue
            nums_ok = any(c.isdigit() for c in a if c and c not in labels)
            ans_ok = any(re.fullmatch(r"[A-DＡ-Ｄ]{1,4}", c)
                         for c in b if c and c not in labels)
            if not (nums_ok and ans_ok):
                continue
            for num, ans in zip(a, b):
                num = (num or "").strip()
                ans = (ans or "").strip()
                if num.isdigit() and re.fullmatch(r"[A-DＡ-Ｄ]{1,4}", ans):
                    mapping[int(num)] = ans
    return mapping


def _normalize_answer_table_evidence(man, lines):
    """T20BF 主线：共享答案表 → answer_evidence(type=answer_table)。

    仅源文事实搬运，不猜：
      - 已有 answer_evidence.value / type=absent → 不动
      - answer_lines 必须指向含 <table> 的源行
      - 仅当本单元 question_numbers 全部能取到**唯一单字母** A–D 才写入
      - 多题号/自由文本/解析失败 → 保持无证据（unknown，不伪造 full）
    形状对齐既有 chem 定点产物：
      {type: answer_table, lines: [L,L], value: "D", shared: true}
    """
    notes = []
    n = len(lines)
    fw = str.maketrans("ＡＢＣＤ", "ABCD")
    for u in man.get("units", []):
        uid = u.get("unit_id")
        ae = u.get("answer_evidence") if isinstance(u.get("answer_evidence"), dict) else {}
        if (ae.get("value") or "").strip() or ae.get("type") == "absent":
            continue
        al = u.get("answer_lines")
        if not isinstance(al, (list, tuple)) or len(al) != 2:
            continue
        try:
            a0, a1 = int(al[0]), int(al[1])
        except (TypeError, ValueError):
            continue
        if a0 < 1 or a1 > n or a0 > a1:
            continue
        block = "\n".join(lines[a0 - 1 : a1])
        if "<table" not in block:
            continue
        mapping = _parse_labeled_answer_table(block)
        if not mapping:
            continue
        qns = u.get("question_numbers") or []
        if not qns:
            continue
        vals: list[str] = []
        raws: list[str] = []
        ok = True
        for q in qns:
            try:
                key = int(q)
            except (TypeError, ValueError):
                ok = False
                break
            raw = (mapping.get(key) or "").strip()
            if not re.fullmatch(r"[A-DＡ-Ｄ]", raw):
                ok = False
                break
            raws.append(raw)
            vals.append(raw.translate(fw))
        if not ok or not vals:
            continue
        # 仅单题号 + 单字母可作整题完整答案；多题号复合保持 unknown。
        if len(vals) != 1:
            continue
        value = vals[0]
        raw_val = raws[0]
        # 值必须落在源行内（与 completeness 规则一致）。
        # 全角字母先折叠再比对：源文可能是「Ｂ」，证据值是「B」。
        if (value not in block and raw_val not in block
                and value not in block.replace(" ", "")):
            continue
        u["answer_evidence"] = {
            "type": "answer_table",
            "lines": [a0, a1],
            "value": value,
            "shared": True,
        }
        notes.append(
            f"{uid}: answer_table value={value!r} @L{a0}-{a1} "
            f"→ answer_evidence (shared table)"
        )
    return notes


def model_tag():
    """Metadata model tag only; real LLM calls use resolve()."""
    return llm_provider.default_model_tag(ROOT)

# （v2.1：call_llm 直接返回 usage，为并发执行消除共享全局状态）


def call_llm(prompt, max_tokens=50000, temperature=0.1, retries=4):
    cfg = load_cfg()   # 惰性:配置缺失在此显式抛 FileNotFoundError(H-01)
    body = json.dumps({
        "model": cfg["model"],
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }).encode("utf-8")
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                cfg["base_url"].rstrip("/") + "/chat/completions",
                data=body,
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {cfg['api_key']}"},
            )
            with urllib.request.urlopen(req, timeout=600) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choice = data["choices"][0]
            content = (choice.get("message") or {}).get("content") or ""
            if choice.get("finish_reason") == "length":
                raise RuntimeError(f"输出被 max_tokens={max_tokens} 截断")
            if not content.strip():
                raise RuntimeError(f"空回复 finish_reason={choice.get('finish_reason')}")
            return content, (data.get("usage") or {})
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                # 限流/服务端错误:指数退避(30/60/120/240s),不做无谓短重试
                wait = 30 * (2 ** attempt)
                time.sleep(wait)
            elif 400 <= e.code < 500:
                # 4xx (non-429): immediate failure — retrying cannot fix a client error
                raise RuntimeError(_redact(f"LLM 调用失败 (HTTP {e.code}): {e.reason}"))
            else:
                time.sleep(5 * (attempt + 1))
        except Exception as e:
            last_err = e
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(_redact(f"LLM 调用失败: {last_err}"))


def extract_json(text):
    """从 LLM 回复提取 JSON（容忍 ```json 围栏与前后杂文；带常见损坏修复）。"""
    cands = []
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        cands.append(m.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        cands.append(text[start:end + 1])
    if not cands:
        raise ValueError("回复中未找到 JSON")
    last_err = None

    def _insert_missing_commas(s: str) -> str:
        """确定性修复 LLM 常见漏逗号（token 跨行相邻）。不改字符串内内容（JSON
        字符串不允许裸换行，prompt 已约束）。"""
        return re.sub(r'([}\]"\d])\s*\n\s*(["{\[])', r'\1,\2', s)

    for c in cands:
        for s in (c,
                  re.sub(r",\s*([}\]])", r"\1", c),          # 去尾逗号
                  re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", c),  # 去控制字符
                  _insert_missing_commas(c),
                  _insert_missing_commas(re.sub(r",\s*([}\]])", r"\1", c))):
            try:
                return json.loads(s)
            except json.JSONDecodeError as e:
                last_err = e
    raise ValueError(f"JSON 解析失败: {last_err}")


def rel_out(f, root):
    """R24-A2:路径归属计算。startswith 判断有前缀混淆陷阱
    （'Ocr-markdown2' 会绕过 'Ocr-markdown' 导致 relative_to 崩整批），必须 try/except。"""
    try:
        return f.relative_to(root)
    except ValueError:
        return Path(f.name)


def grade_subject_from_rel_path(rel_path):
    """Producer grade/subject 映射（Owner 定稿封闭 + P2 白名单）。

    输入：源 md 完整相对路径（等价于台账 output_rel），如 会考/化学/xxx.md。
    subject = 路径第二段，仅在白名单内才取用；否则 None。
    grade 规则按序命中；无法判定时返回 None（不兜底写高三）。
    返回 (grade, subject, grade_source)。
    """
    p = str(rel_path).replace("\\", "/")
    parts = [x for x in p.split("/") if x]
    raw_subject = parts[1] if len(parts) >= 2 else None
    # P2: 白名单校验 — 会考/合格考/run-xxx/Project 等层级不得误判为学科
    subject = raw_subject if raw_subject in VALID_SUBJECTS else None

    if "高一" in p:
        return "高一", subject, "path_keyword:高一"
    if "高二" in p:
        return "高二", subject, "path_keyword:高二"
    if "高三" in p:
        return "高三", subject, "path_keyword:高三"
    if any(k in p for k in ("会考", "合格考", "学业水平考试")):
        return "高一", subject, "path_keyword:会考/合格考/学业水平考试"
    if "高考真题" in p or "高考" in p:
        return "高三", subject, "path_keyword:高考"
    if any(k in p for k in ("竞赛自招", "强基", "博雅", "领军", "自招")):
        return "高三", subject, "path_keyword:竞赛自招/强基/博雅/领军/自招"
    # 五年级真值输出（禁止并入 fallback → 高三），由导入层按 {高一,高二,高三} 剔除
    if "五年级" in p:
        return "五年级", subject, "path_keyword:五年级"
    # P2: 无法判定时不写错值
    return None, subject, "fallback"


def number_lines(text):
    lines = text.splitlines()
    numbered = "\n".join(f"[L{i+1:04d}] {l}" for i, l in enumerate(lines))
    return lines, numbered


INTERVAL_ROLES = ("stem_lines", "options_lines", "answer_lines", "explanation_lines",
                  "extra_lines", "material_lines", "questions_lines")

# P2.1-c 答案证据类型词表(prompt v2.4;absent=源卷确无答案,不猜测)
AE_TYPES = ("answer_lines", "inline_in_explanation", "answer_table", "range_string", "absent")


def clamp_intervals(man, n_lines):
    """确定性行号兜底（R24-A3/R7）：越界截断到 [1, n_lines]，倒置交换。
    LLM 偶发多报/写反行号 → 锚点错乱（C10 不配对）。返回修复记录列表。

    G3-B B1（F-3）：**新结构字段禁止 clamp**——sub_questions 行区间、materials
    行区间、grouping_statements/figures/uncertainty 的行号引用**不在本函数范围**
    （INTERVAL_ROLES 只含旧行为字段）；越界/倒置只由 G9-STRUCT 报 issue 阻断，
    绝不静默修正（静默 clamp = 把结构错误伪装成合法数据）。"""
    notes = []
    for u in man.get("units", []):
        for role in INTERVAL_ROLES:
            v = u.get(role)
            if isinstance(v, list) and len(v) == 2 and all(isinstance(x, int) for x in v):
                s2 = max(1, min(v[0], n_lines))
                e2 = max(1, min(v[1], n_lines))
                if s2 > e2:
                    s2, e2 = e2, s2
                if [s2, e2] != v:
                    u[role] = [s2, e2]
                    notes.append(f"{u.get('unit_id')}/{role}: 越界/倒置行号 {v} → [{s2},{e2}]")
    return notes


PROMPT_VERSION = "v4-g3-structure-20261116"

PROMPT_HEAD = r"""你是试题切片专家。这是一份高中教师版试卷的 OCR Markdown（每行前有行号 [Lxxxx]）。
你的任务：识别出全部"完整题目单元"，输出 JSON。只引用行号，不要转录任何题目正文（答案结构化字段除外）。

【最高规则：PDF 是唯一事实源】
0. 你的职责是忠实理解并结构化源文，不是纠错：
   - 源文（含 OCR 文本）中的错字、病句、答案错误、缺图、内容矛盾，一律照实保留，绝不按常识或教材知识"改正"。
   - 源文不同区域（答案区/解析区/选项区/题干）对同一内容给出不同文字时，**两边都保留**，
     在 answer_conflicts 中登记各自版本和行号，绝不自行选择"正确"的一个。
   - 答案只能来自源文明文写出的内容。绝不推断、绝不补全看似合理的答案。
   - 若某处疑似 OCR 失真（如化学式电荷丢失），在对应条目的 note 里标注"疑似 OCR 失真"，
     但 value_text 仍抄录 OCR 文本原样，不得替换。

【根本规则】
1. 入库单元=完整可解的题：题干+选项（选择题）+配图/配表格（如有）+标准答案。详解如有也纳入。
2. 【综合题判定】unit_type=composite_question 的成立依据 basis ∈ {A, B, D}（可多值并存，
   逐项记入 classification.basis）。**material_lines 是否存在不是综合题的必要或排除条件**：
   - A 共享前提与材料依赖：题目间存在实质性共同前提/共享材料/实验过程/统一图表/共同情境，
     小问须依赖共用信息才能完整正确解答。小问能分别给答案 ≠ 能脱离共享材料独立解答。
     混合依存（部分小问涉前提、部分可独立）保留在组内并标注 uncertainty，不拆不并；
     链式依赖（"(2) 用 (1) 结果"）算共用前提。
   - B 明确的共同题目任务单元：命题者以题目本身的指令/组织结构把若干题组织成同一任务
     （如"阅读下面材料，回答第 9—11 题"）。**即使各题可独立作答也不推翻组合关系**。
     题号连续/版面相邻/同题型/同分值/同分节标题、"本大题共 N 小题"等纯计数、选考任选
     指令，**均不能单独**建立组题关系。
   - D 印刷原子性：**单个印刷题号单元（single printed number）**内含小问/最小可答项
     （如 "1." 下 (1)(2)(3)；15 空的完形）→ 1 个 Question。分节标题与"本大题共 N 小题"
     不是印刷题号单元，不得凭连续编号推断合并或拆分。
   无材料而 B/D 成立的照样是综合题（如"解答下列问题：(1)…(2)…"、印刷大题内多小问）。
   各自独立成篇的多段材料（语法填空 A/B/C 三段短文、彼此独立的几首古诗）不共享前提，
   按印刷分篇各自成单元，绝不并成一个单元。
3. 【独立题判定】能独立解答只是独立题的必要前置，不是充分条件——A/B/D 均不成立且各题
   独立可解，才是 standalone_question。切勿把不相干的独立题合并。
   【同措辞三语义，按上下文判定】完形填空 N 空 = 1 题（文章即题）；数学"本题共 N 小题"
   = N 道独立题；一段材料下 N 个印刷题号 = 1 道综合题。
   【听力成组】每段对话/独白音频即共用前提：同一段音频承载 ≥2 题 → 成组为 1 个综合题；
   单题音频（一段短对话只对应 1 题）按独立题记录，不并入全节。
4. 每个子题都必须有答案。答案可能有多种形态：逐题标注、区间连写（如"1-5 ACDBA"）、
   答案表格（数字行/字母行成对）、【答案】标记段——全部识别出来并归属到对应题目。
   独立的【答案】行（如 "2.【答案】D"、"5. 【答案】B"）本身必须落在 answer_lines
   区间内——answer_lines 至少要覆盖【答案】标记行，即使它与【解析】【详解】相邻。
4b. 答案证据：每个题目单元必须输出 "answer_evidence" 对象：
   {"type": "...", "lines": [起始行号, 结束行号] 或 null, "value": "..." 或 null, "shared": true 或 false}
   - type=answer_lines:存在独立答案行/答案区且 answer_lines 已圈中它;evidence lines 填同一区间。
   - type=inline_in_explanation:全卷无独立答案行,答案结论内嵌在【解答】【详解】块中
     （如块内"故选 D。""C符合题意"）：此时 answer_lines 填 null,evidence lines 圈结论所在行。
   - type=answer_table:答案由多题共享的答案表格给出;lines 圈该表所在行。
   - type=range_string:答案由区间连写给出（如"1-5 ACDBA"）;lines 圈该串所在行。
   - type=absent:源卷确无本题答案;lines 和 value 都填 null。
   - value:只允许抄录源文明文写出的答案值（"故选 D"→"D","1-5 ACDBA"第3题→"B"）;
     源文无明文答案值就填 null。绝不推断、绝不补全一个看似合理的答案。
   - shared:证据行区内含有**不属于本单元题号**的答案（整张答案表、多题连写答案串
     如"21\. B 22\. C 23\. A"、多题共用一行）时必须 true;区内只有本单元答案时填 false。
   4c. 答案完整性："answer_completeness"："full"|"partial"|"unknown"。
   - full：答案范围完整覆盖本题原卷答案内容（有明文值+源行，或范围已确认覆盖全部作答要求）；
   - partial：有证据表明截断/遗漏/只覆盖部分小问；
   - unknown：证据不足以确认完整。禁止把「没发现不完整」写成 full。
     shared=true 时 value 必须给出本单元各题的明文答案值（逐题定位,如多小题 "21.B 22.C 23.A"）。
4c. 答案边界（硬性,P2.1-e 答案区间污染修复）：
   - answer_lines 只圈本单元实际需要消费的答案证据:绝不圈题干/材料,绝不圈只属于他题的答案行。
   - 紧跟题目的题区内联【答案】块属于答案区:不圈入 stem/questions 区间,由 answer_lines 圈定。
   - 同一题答案在卷中出现两处（题区一份、卷末答案区一份）时,answer_lines 圈其中一处即可
     （优先卷末答案区）,另一处不圈入任何区间。
   - 答案表/连写答案串为多题共享时,answer_lines 允许圈整个共享区,但 answer_evidence 必须
     shared=true 且 value 给本题明文答案值。绝不为了"只圈自己的"把共享答案表切碎。
4d. 结构化答案全集 answers[]（必填，本轮核心）：
   每个题目单元必须输出 "answers" 数组，逐答案单元登记（一个填空空位=一个条目；一个简答小问=一个条目）：
   {
     "sub_ref": "所属小问的 sub_id（见 4g）" 或 null（独立题/整题答案）——答案归属的显式绑定键，
     "sub_label": "(1)"（小问印刷标签）或 null（独立题/整题答案），
     "slot_id": "(1)#1"（小问内第 1 空）/ "ans#1"（独立题多空位第 1 空）/ null（单答案无空位语义）,
     "value_text": "答案原文（抄录源文）" 或 null（图片答案/争议空位时为 null）,
     "asset_ref": "canonical asset_id（如 img_in_image_box_150_396_396_557，不带扩展名；文件=asset_id+\".jpg\"）" 或 null,
     "form": "verbatim|compressed|combined|descriptive",
     "source_region": "answer_area|answer_table|explanation_area|stem_area|material|unknown（题干/选项区文字用 stem_area）",
     "evidence_lines": [起始行号, 结束行号] 或 null,
     "status": "resolved|disputed|missing|unattributed",
     "missing_reason": "extraction_gap|source_not_provided|null",
     "note": "..." 或 null
   }
   - **答案全集自检**：composite 单元的小问数、每小问空位数（题干 ___ 数量）必须与 answers 条目数对齐；
     源文答案区的编号集合（如 (1)-(8)）必须逐条被 answers 覆盖。对不上的必须如实标 status，
     绝不静默少条目，也绝不多造条目。
   - 归属不得靠"字符串相邻"或"按分号切分"猜定：答案↔小问/空位的关系必须由题面语义和源文排版确定；
     确定不了就填 status=unattributed 并保留内容。
   - 答案出现在解析区（如"故选 A"）时，它仍是正式答案：status=resolved，
     source_region=explanation_area，不得因为不在答案区而漏掉。
   - source_region 只描述内容在源文档中的**区域身份**，不描述其功能角色：
     【解答】【详解】块内的范文/高分句型/结论一律 source_region=explanation_area
     （此时 answer_lines 填 null、answer_evidence.type=inline_in_explanation），
     即使它是"参考答案"性质的范文；教师版题干内已填的空答案属于 stem_area。
   - 图片答案（答案本体是结构式/图表截图）：value_text=null，asset_ref 填 canonical
     asset_id（不带扩展名，如 img_in_image_box_150_396_396_557）；
     文字+图片混合（如"有 6 种，结构简式见图"）拆成两个条目（各自 slot_id）。
     普通题干插图不得写入 answers。
   - 图片归属按版面坐标判断（图片行附有〔p页 box x0,y0-x1,y1〕）：
     ①同一 y 带（y 区间基本重叠）的多张图构成一行图栏，与该行上/下最近的编号标签行按 x 左右位置对应；
     ②图片常排在所属编号文字的正上方或右侧——当图片行夹在折行文字之间（前文词中截断、
     后文续接并出现编号）时，归属**折行处的那个编号**，不得并入折行前的编号；
     ③图片 box 的 y 远离某编号所在行带（如在另一页页首、紧邻解析文字）时，它是解析配图/内联结构，
     不得当作答案图；
     ④仍无法判断时 status=unattributed，note 写明"图片归属歧义"及坐标。
   - 争议空位（答案区与解析区不一致）：该条目 status=disputed、value_text=null，
     两区版本写入 answer_conflicts（见下）。
   - 源文确实没给答案：status=missing、missing_reason=source_not_provided；
     答案应该存在但源文没找到：status=missing、missing_reason=extraction_gap。两者不得混用。
   - 作文/写作题：范文、高分句型、立意提示都算答案内容（form=verbatim 或 compressed，
     source_region 如实填写），note 注明"essay/reference-answer 候选（Contract 口径待定）"，不得丢弃。
4e. 源内冲突登记 answer_conflicts（存在冲突时必填）：
   [{"sub_label": "(2)", "slot_id": "(2)#2", "versions": [
       {"value_text": "王五", "source_region": "answer_area", "evidence_lines": [1143,1143]},
       {"value_text": "王玉", "source_region": "explanation_area", "evidence_lines": [1135,1135]}]}]
   - versions[].value_text 只存源文文字**本体**（选项词/公式/答案文字），禁止包装
     "选项 D 文字：wandered（题区选项 L0053）"这类描述前缀或定位后缀——定位写 evidence_lines。
   - versions[].source_region 如实填写：题区选项文字用 stem_area、解析区用 explanation_area、
     卷末答案区用 answer_area、答案表格用 answer_table；禁止用 unknown 逃避定位
     （确不可判定时才用 unknown 并在 note 说明）。
   冲突两边都保留，不裁定、不纠正、不排除题目。
4f. value_text 是你的「声明」：系统会按你给的 evidence_lines 从源文确定性抽取答案文本并逐字核验。
   - form=verbatim 声明 = 该值应与源文抽取结果逐字一致（含源文中的 \ ^ $ 等标记原样，不要改写为箭头、纯文本或其他记法）。
   - 核验不一致时以源文抽取为准并记录 mismatch，你的原文保留为声明记录；不要为通过核验而猜测、润色或自行转写。
   - 无法逐字抄录时如实使用 compressed/combined/descriptive 并保留 evidence_lines，不要把压缩/转写声明为 verbatim。
4g. 【结构标注 sub_questions[]】（composite_question 至少 1 条；standalone 无小问填 []）
   这是**结构标注不是拆题**——单元仍是一道题：
   [{"sub_id": "S1"（unit 内唯一稳定 id）, "label": "（1）"（印刷小问标签**照抄源文形态**，
   无编号填 null）, "label_kind": "printed_number|sub_label|composite_label|unlabeled",
   "parent_sub_id": "父小问 sub_id"（无父填 null；"(2)(ⅰ)" 型嵌套时 (2)(ⅰ) 的 parent 是 (2)）,
   "order": 1, "line_start": 起, "line_end": 止（小问**题面**行区间——绝不含答案/解析行）,
   "materials_used": ["M01"]（本小问依赖的材料 id；不依赖填 []，多对多）,
   "answer_refs": ["(1)#1"]（指向 answers[].slot_id，可多条）,
   "figure_refs": ["F1"]（指向 figures[].figure_id）,
   "answer_entry_count": 1（本小问最小可答项数 = 归属本小问的 answers 条目数；
   无自身答案的父/聚合小问填 0；一问多空位 = 同一 sub_ref 对应多条 answers，逐空登记）,
   "uncertainty": null 或 {"object": "...", "reason": "..."}}]
   - 行区间必须在本单元**题面区**内（不含 answer_lines/explanation_lines）；
     子小问区间 ⊆ 父小问；层级由 parent_sub_id 显式声明，不得依赖标签正则事后猜。
   - label 必须能在 [line_start,line_end] 源行内**原样找到**（允许全半角差异）。
4h. 【判据与声明的完整表达】
   classification（每单元必填）：
   {"unit_type": "composite|standalone|unknown"（与外层 unit_type 对应：composite↔
   composite_question、standalone↔standalone_question；**判定不确定填 unknown** 并在
   uncertainty 说明，绝不伪装确定）, "basis": ["A","B","D"]（composite 必填非空数组，
   只写 A/B/D；standalone 填 null）, "independent_solvability": "yes|partial|no|unknown",
   "evidence_refs": [[起,止], ...]（判定所依据的行号，可多段）}
   grouping_statements[]（B 判据证据，逐条声明登记；无相关声明填 []）：
   {"statement_id": "GS1", "basis_text": "声明原文**照抄源文**", "evidence_locator":
   {"line_start": 起, "line_end": 止}, "covered_range": "9—11"（照抄声明的覆盖范围，
   无范围填 null）, "covered_sub_ids": ["S1","S2"], "triage": "explicit_grouping|
   shared_dependency|section_count_only", "gt_conflict": false, "reason": "判定理由",
   "excluded_counterexample": "排除的反例或 null"}
   - triage 语义（单值）：explicit_grouping=确有共同任务单元（允许合并）；
     shared_dependency=只声明共享材料/前提**未点名覆盖范围**（不单独构成 B）；
     section_count_only=纯计数/分节说明（如"本大题共 N 小题"，**不得合并**）。
   - **tie-break**：声明同时建立共用前提且点名覆盖范围（"阅读下面材料，回答第 9—11 题"）
     → triage=explicit_grouping。gt_conflict 是独立冲突登记状态（与题库 GT 边界冲突时置
     true），**不是** triage 取值。
   materials[]（unit 内多材料；一问多料/多问一料/不同问不同料/无料均可）：
   [{"material_id": "M01", "label": "材料一" 或 null, "line_start": 起, "line_end": 止}]
   ——material_lines 照旧必填（兼容投影 = materials 并集），小问归属用
   sub_questions[].materials_used 显式引用。
   figures[]（本单元图表清单；无图填 []）：
   [{"figure_id": "F1", "asset_ref": "img_xxx" 或 null, "evidence": {"line_start": 起,
   "line_end": 止}, "applies_to": ["S1"]（关联小问 sub_id；关联整题填 []）}]
   uncertainty（结构不确定时必填；确定时省略或 null）：
   [{"object": "不确定的对象", "reason": "原因", "affects": ["S1"],
   "evidence_locator": {"line_start": 起, "line_end": 止} 或 null}]
   ——不确定**如实标注**，绝不伪装确定。
   answers[].sub_ref（每条答案必填）："sub_ref": "所属小问 sub_id"（整题/独立题答案填
   null）——答案归属靠它显式绑定，不得靠标签字符串猜配。
5. 题干中与解题无关的卷面指令（"本大题共3小题，共12分""请将答案填涂在答题卡上"
   "考试时间""注意事项"）不纳入任何单元的行区间。但解题必需的要求（"任选三小题作答"
   "结果保留两位小数""不少于100词"）属于题干。
6. 作文题（题干要求+范文/参考答案）算一个完整单元。
7. OCR 噪音题号（如 "5.\" 、全角 "１．"、"### 12."）都是题号，按数字识别。
11. 入库的是 question，不是 paper：试卷级结构行绝不纳入任何单元区间——
   试卷标题（"# 2021 北京三十一中高一（下）期中化学"）、大题标题
   （"## 一、 单选题（共45题，每题1分，共45分）"）、"参考答案/答案与解析"标题、
   班级/姓名/学号/日期、考试时间/满分/注意事项。单元区间从题目正文第一行开始。
   （注意："### 12." 这类 OCR 噪音题号行是题目的一部分，与此规则无关。）
8. 表格、图片（<img> 标签）行必须保留在相应单元的行区间内，不得遗漏。
   每一行含 <img> 或表格的行都必须被某个单元的区间覆盖——包括紧跟选项字母（如 "## D" 后）
   的图片、材料题的图片簇、以及答案/详解区里重复出现的图片。绝不允许留下无人认领的图片行。
   特别注意"题前图"版式：PDF 常把题图排在题号行的正上方（图行之后紧邻 "30. 题干…"行），
   该图属于其后的题目——stem_lines 起点必须前移到图行，把它纳入本题区间。
8b. 语义引用规则（P2.2 圈定遗漏修复）：题干、选项或题目内容**明确引用**某幅图/表/装置/
   实验图（“如图”“见图”“如图所示”“由图可知”“下图”“实验装置如图”等）时，该图所在的源行
   **必须包含在本题的行区间内**（stem_lines 起点前移，或排版漂移时放 extra_lines）。
   - 只在引用语义成立时纳入；**绝不因为图片离本题近就纳入**，也不引入“最近题目”这类
     按距离归属的规则。无明确题干引用的邻近图片行不圈入。
   - 图片归属只有两种合法落点：题目区间（stem/questions）或材料区间（material）；
     不要为此建立任何新的图片归属结构或关系字段。
   - **选项配图版式（理化常见，必须遵守）**：每个选项字母常独占一行（A. / B. / C. / D.），
     该选项的图排在字母行之后。此时 options_lines 必须**延伸覆盖到末选项的配图行**——
     选项区的终点是最后一个选项（含其配图）的最后一行，而不是最后一个字母行。
     切勿让配图落在 options_lines 之外变成无人认领的行。
8c. 【布局证据使用边界（QCORE-OCR-EXTRACTION-FIDELITY-01）】：
    prompt 中的 `〔L pN bID rel=inline|block_before|block_after textL=… bbox=…〕`
    与 `〔RISK …〕` 只是**来源定位与图文关系证据**，不是题目正文，不是新的题目内容。
    - 不得依据这些标记生成、补写、改写、翻译或补全任何题干、选项、答案、图中文字或化学结构；
    - 不得把 bbox 重叠直接当作 Unit 归属的充分证据；仍需题干引用语义、Unit 边界和源文行证据；
      证据不足时填 uncertainty / unattributed，不得猜配；
    - `math_echo_without_image` 表示 OCR 只有文字回声、没有图像资产：不得据此生成或合成结构图，
      只能如实标注缺失；
    - `multi_image_groups` 只是同页同带的分组证据：不得自动推断为表格、选项组或固定网格；
    - 不新增额外的图片归属字段；图片归属仍写入既有 stem/questions/material 行区间。
9. 【评分标准】类行并入该题答案区间。
10. 详解区（【分析】【解答】【点评】【详解】等）如有，单独一个行区间。

【输出 JSON 格式（严格遵守，仅输出 JSON）】
{
 "units": [
  {
   "unit_id": "Q1",
   "unit_type": "standalone_question",
   "classification": {"unit_type": "standalone", "basis": null, "independent_solvability": "yes", "evidence_refs": [[6,9]]},
   "section": "一、选择题",
   "printed_number": "1",
   "question_numbers": [1],
   "original_question_type": "single_choice|multiple_choice|fill_in|short_answer|essay|cloze|reading|grammar_fill|vocabulary_fill|seven_to_five|reading_expression|true_false",
   "stem_lines": [起始行号, 结束行号],
   "options_lines": [起始行号, 结束行号] 或 null,
   "extra_lines": [起始行号, 结束行号] 或 null,
   "materials": [],
   "sub_questions": [],
   "figures": [],
   "grouping_statements": [],
   "answer_lines": [起始行号, 结束行号] 或 null,
   "answer_evidence": {"type": "answer_lines|inline_in_explanation|answer_table|range_string|absent", "lines": [起始行号, 结束行号] 或 null, "value": "答案值原文" 或 null, "shared": true 或 false},
   "answer_completeness": "full|partial|unknown",
   "answers": [
     {"sub_ref": null, "sub_label": null, "slot_id": null, "value_text": "答案原文", "asset_ref": null,
      "form": "verbatim", "source_region": "answer_area", "evidence_lines": [起,止],
      "status": "resolved", "missing_reason": null, "note": null}
   ],
   "answer_conflicts": [],
   "explanation_lines": [起始行号, 结束行号] 或 null
  },
  {
   "unit_id": "U2",
   "unit_type": "composite_question",
   "classification": {"unit_type": "composite", "basis": ["A","B"], "independent_solvability": "partial", "evidence_refs": [[16,22]]},
   "section": "三、阅读理解",
   "printed_number": "2",
   "question_numbers": [2,3,4,5],
   "original_question_type": "reading",
   "material_lines": [起始行号, 结束行号],
   "questions_lines": [起始行号, 结束行号],
   "options_lines": [起始行号, 结束行号] 或 null,
   "materials": [{"material_id": "M01", "label": null, "line_start": 起, "line_end": 止}],
   "sub_questions": [
     {"sub_id": "S1", "label": "(1)", "label_kind": "sub_label", "parent_sub_id": null,
      "order": 1, "line_start": 起, "line_end": 止, "materials_used": ["M01"],
      "answer_refs": ["(1)#1", "(1)#2"], "figure_refs": [], "answer_entry_count": 2,
      "uncertainty": null}
   ],
   "figures": [{"figure_id": "F1", "asset_ref": null, "evidence": {"line_start": 起, "line_end": 止}, "applies_to": ["S1"]}],
   "grouping_statements": [
     {"statement_id": "GS1", "basis_text": "阅读下面的材料，完成下列各题。",
      "evidence_locator": {"line_start": 16, "line_end": 16}, "covered_range": null,
      "covered_sub_ids": ["S1"], "triage": "shared_dependency", "gt_conflict": false,
      "reason": "只声明共享材料，未点名题号范围", "excluded_counterexample": null}
   ],
   "answer_lines": [起始行号, 结束行号] 或 null,
   "answer_evidence": {"type": "answer_lines|inline_in_explanation|answer_table|range_string|absent", "lines": [起始行号, 结束行号] 或 null, "value": "答案值原文" 或 null, "shared": true 或 false},
   "answer_completeness": "full|partial|unknown",
   "answers": [
     {"sub_ref": "S1", "sub_label": "(1)", "slot_id": "(1)#1", "value_text": "…", "asset_ref": null,
      "form": "verbatim", "source_region": "answer_area", "evidence_lines": [起,止],
      "status": "resolved", "missing_reason": null, "note": null},
     {"sub_ref": "S1", "sub_label": "(1)", "slot_id": "(1)#2", "value_text": null, "asset_ref": "img_xxx",
      "form": "descriptive", "source_region": "answer_area", "evidence_lines": [起,止],
      "status": "resolved", "missing_reason": null, "note": "图片答案"}
   ],
   "answer_conflicts": [],
   "explanation_lines": [起始行号, 结束行号] 或 null
  }
 ]
}
注意：
- 行号用阿拉伯数字整数，区间必须覆盖该内容实际所在行。
- extra_lines 仅在本题的配图/表格因排版漂移到题干区间之外时使用（如题9的图被排到题11之后）；
  此时 stem_lines 只圈题干自身文字，漂移的图/表行放 extra_lines。绝不允许用 stem_lines
  去吞并中间其他题目的行。正常情况 extra_lines 填 null。
- 综合题（composite_question）**整块就是一道题，不拆子题**：questions_lines 圈整块题目区
  （文章+选项/各小题，从材料首行到末尾配图）；material_lines 圈其中的材料/文章部分，
  **material 嵌套在 questions 内部**（material ⊆ questions）。完形填空里带空格的文章本身
  就是题目，文章到首个选项行之间都算 material；阅读题的 material 是文章，各小题在文章之后
  （仍在 questions 区内）。answer_lines 是这道综合题整体的答案区。
  **必须输出 sub_questions[] 结构标注**（见 4g）：小问实体+层级+区间+归属——这是结构标注，
  不是拆题，单元仍是一道题；answers[] 仍按小问/空位逐条登记并用 sub_ref 显式归属（见 4d/4h）。
- 综合题若含选择题选项（共享材料后多道小题各自有 A/B/C/D），仍须声明 options_lines：
  圈住该综合题 questions 区内实际出现的选项行范围（可覆盖多小题选项）。
  非选择题综合题（简答/阅读表达等）填 null。
- 所有题目必须出现且只出现在一个单元里；题号连续覆盖全卷。
- unit_id 用**稳定顺序编号**：按单元出现顺序命名 U1、U2、U3…（或 Q1、Q2、Q3…），
  严禁用题号区间命名（如 "U2-5"）或按题号重编号——unit_id 是入库身份，须与卷面单元顺序一一对应。
- 试卷末尾的标题行、页眉页脚不纳入。
- 综合题的 question_numbers 填这道大题本身的题号（如完形填空是第11题就填 [11]）。
- 【题号身份规则(R33 审查后 v2.3)】question_numbers 是入库题目身份,必须是全卷唯一编号:
  * 试卷各分节依次编号(单选 1-25 后非选择题印刷"1.-9.")时,后续分节必须归一到全卷编号:
    以答案区键位为准——答案区"26.【答案】…"表明非选择题第1题实为全卷第26题,填 [26];
    答案区无明确键位时,按前面分节已出现的最大题号顺延(选择题到25,则非选择题"1."填26)。
  * 选考模块("请在以下三个模块试题中任选一个模块作答")各模块内印刷题号本来相同,
    question_numbers 保留印刷题号,但必须用 section 字段区分模块。
  * 每个单元必须输出 "section" 字段:所属分节标题(如"二、非选择题""《有机化学基础》模块试题"
    "考点2 物质的检验、分离和提纯"),无分节时填 null。
  * 每个单元必须输出 "printed_number" 字段:卷面实际印刷的题号原文(字符串,如"1""26"),
    与 question_numbers 分开记录——印刷题号是源事实,入库题号是归一化结果,二者不同必须
    都能查到(非选择题印刷"1."而入库 26 时,printed_number="1", question_numbers=[26])。
    卷面无印刷题号(如作文)填 null,绝不允许把入库题号直接抄作印刷题号。
- 教师用书/专题汇编中每个例题组各自从 1 编号是真实形态:保留印刷题号,用 section 字段标识例题组。
- 卷末作文等若没有印刷题号，按全卷顺序顺延编号（如前一题是 43 就填 44）。
- 只输出一个合法 JSON 对象本身：不要任何解释文字，字符串内不要未转义的换行或引号，
  不要尾逗号，不要注释。
"""


def build_prompt(doc_meta, numbered):
    meta = f"文档元数据：{doc_meta}\n" if doc_meta else ""
    return (f"[prompt_version={PROMPT_VERSION}]\n" + PROMPT_HEAD + "\n" + meta
            + "\n【试卷内容】\n" + numbered + "\n\n请输出 JSON。")


PAPER_LINE = re.compile(
    r"^#{1,4}\s*\d{4}\s*北京"                      # 试卷标题
    r"|^#{1,4}\s*[一二三四五六七八九十]+\s*[、．.]\s*"
    r"(单选|选择|多选|填空|非选择|简答|实验|计算|作文|书面表达|阅读|完形|听力|解答|判断)"  # 大题标题
    r"|^#{1,4}\s*参考答案|^#{1,4}\s*答案与解析|^#{1,4}\s*评分标准"
    r"|共\s*\d+\s*(小题|题).{0,12}(共\s*\d+\s*分|每题|每小题)"
    r"|^班级[：:]|^\s*姓名[：:]|^\s*学号[：:]"
    r"|考试时间\s*\d|满分\s*\d+|^\s*注意事项")


_ANS_NUM_AFTER = re.compile(r"【答案】\s*(\d{1,3})\s*[\.．、]")
_ANS_NUM_BEFORE = re.compile(r"(\d{1,3})\s*[\.．、]\s*【答案】")


def answer_line_nums(text):
    """从【答案】行解析题号(前缀"2.【答案】D"/后缀"【答案】60. …"两种版式)。
    用于 P2.1-e 重复答案块判定:同题答案已在他处圈定时,未覆盖的第二处降 warning。"""
    nums = {int(m.group(1)) for m in _ANS_NUM_AFTER.finditer(text)}
    nums |= {int(m.group(1)) for m in _ANS_NUM_BEFORE.finditer(text)}
    return nums


def validate_manifest(man, n_lines, lines=None):
    """确定性校验：行号合法、题号覆盖、答案存在。返回 (问题列表, 汇总)。

    分节重号（如单选 1-45 与填空 1-11 各自从 1 编号）是真实试卷形态，
    R31 起以 (section, 题号) 为身份键区分:同分节重复=身份冲突(issue);
    不同分节同号合法(warning)。无 section 字段的存量数据按全卷题号判定。
    """
    issues = []
    warns = []
    covered = {}   # (section, 题号) -> unit_id（检测身份冲突,见 R31/BUG-22）

    def chk_range(rg, what, uid):
        if rg is None:
            return
        if (not isinstance(rg, list) or len(rg) != 2
                or not all(isinstance(x, int) for x in rg)
                or rg[0] < 1 or rg[1] > n_lines or rg[0] > rg[1]):
            issues.append(f"{uid}: {what} 行区间非法 {rg}")

    units = man.get("units", [])
    if not units:
        issues.append("units 为空")
    for u in units:
        uid = u.get("unit_id", "?")
        nums = u.get("question_numbers") or []
        if not nums:
            issues.append(f"{uid}: 缺 question_numbers")
        for n in nums:
            # R31:身份键=(section,题号)。同分节重复=身份冲突(升 issue);
            #   不同分节同号(选考模块/汇编)合法,仅记 info 级 warning。
            key = (u.get("section") or "", n)
            if key in covered:
                issues.append(f"{uid}: 题号 {n} 与 {covered[key]} 同分节重复归属(身份冲突)")
            else:
                covered[key] = uid
                flat = [k for k in covered if isinstance(k, tuple) and k[1] == n and k[0] != key[0]]
                if flat:
                    warns.append(f"{uid}: 题号 {n} 与其他分节({flat[0][0] or '无分节'})同号(分节编号,合法)")
        if u.get("unit_type") == "composite_question":
            chk_range(u.get("material_lines"), "material", uid)
            chk_range(u.get("questions_lines"), "questions", uid)
            chk_range(u.get("options_lines"), "options", uid)
            # 综合题整块一道题：material + questions 两个区间
            if u.get("material_lines") is None and u.get("questions_lines") is None:
                issues.append(f"{uid}: 综合题缺 material_lines/questions_lines")
        else:
            chk_range(u.get("stem_lines"), "stem", uid)
            chk_range(u.get("options_lines"), "options", uid)
        chk_range(u.get("answer_lines"), "answer", uid)
        chk_range(u.get("explanation_lines"), "explanation", uid)
        chk_range(u.get("extra_lines"), "extra", uid)
        # P2.1-c 答案证据契约:answer_evidence 可选(v2.3 遗留卷无此字段),
        # 但出现即必须合法;非 absent 证据可替代 answer_lines 的定位作用。
        ae = u.get("answer_evidence")
        ae_locates = False
        if ae is not None:
            if not isinstance(ae, dict):
                issues.append(f"{uid}: answer_evidence 非对象")
            else:
                t = ae.get("type")
                if t not in AE_TYPES:
                    issues.append(f"{uid}: answer_evidence.type 非法 {t!r}")
                elif t == "absent":
                    if ae.get("lines") is not None or ae.get("value") is not None:
                        issues.append(f"{uid}: answer_evidence absent 时 lines/value 必须为 null")
                else:
                    rg = ae.get("lines")
                    if not (isinstance(rg, list) and len(rg) == 2
                            and all(isinstance(x, int) for x in rg)):
                        issues.append(f"{uid}: answer_evidence({t}) 缺合法 lines")
                    else:
                        chk_range(rg, "answer_evidence", uid)
                        ae_locates = True
                    v = ae.get("value")
                    if v is not None and not isinstance(v, str):
                        issues.append(f"{uid}: answer_evidence.value 非字符串")
                    sh = ae.get("shared")
                    if sh is not None and not isinstance(sh, bool):
                        issues.append(f"{uid}: answer_evidence.shared 非布尔")
                    elif sh is True and not v:
                        issues.append(f"{uid}: answer_evidence.shared=true 必须给本题明文 value(逐题定位)")
        if u.get("answer_lines") is None and not ae_locates:
            issues.append(f"{uid}: 无 answer_lines（题号 {nums}）")
        # T20-BF: answer_completeness 缺失 ≠ full；非法值入校验问题。
        ac = u.get("answer_completeness")
        if ac is not None and ac not in ("full", "partial", "unknown"):
            issues.append(f"{uid}: answer_completeness 非法 {ac!r}")
        # SEMANTICS-1：语义完整性字段同枚举校验（保留声明，不参与门槛）。
        acs = u.get("answer_completeness_semantic")
        if acs is not None and acs not in ("full", "partial", "unknown"):
            issues.append(f"{uid}: answer_completeness_semantic 非法 {acs!r}")
        # R11 入库的是 question 不是 paper：试卷级结构行不得进入任何单元区间
        if lines is not None:
            rgs = [u.get("material_lines"), u.get("questions_lines"), u.get("stem_lines"),
                   u.get("options_lines"), u.get("answer_lines"),
                   u.get("explanation_lines"), u.get("extra_lines")]
            for rg in rgs:
                if not rg:
                    continue
                for i in range(max(1, rg[0]), min(rg[1], len(lines)) + 1):
                    if PAPER_LINE.match(lines[i - 1].strip()):
                        issues.append(f"{uid}: L{i} 试卷结构行混入单元区间: {lines[i-1].strip()[:40]}")
    # P2.1-e 答案区间污染族(Answer Span Contamination)最小确定性校验
    # (71/71 人工标注实测形态:整表污染/相邻串题/题干混入,见 charter §10):
    # C-A4 【答案】行覆盖检测(重复答案块放宽) + C-A1 题干区混入答案 + C-A2 答案区混入题干
    # + C-A3 共享答案区必须显式(shared=true + 逐题 value)。
    if lines is not None and units:
        def _rows(rg):
            if isinstance(rg, list) and len(rg) == 2 and all(isinstance(x, int) for x in rg):
                return range(max(1, rg[0]), min(rg[1], len(lines)) + 1)
            return ()
        covered_rows = set()
        ans_rows = set()      # answer_lines/answer_evidence.lines 圈定行(答案身份)
        ans_nums_cov = set()  # 已覆盖【答案】行上解析出的题号(重复答案块判定)
        for u in units:
            for role in INTERVAL_ROLES:
                covered_rows.update(_rows(u.get(role)))
            ae0 = u.get("answer_evidence") if isinstance(u.get("answer_evidence"), dict) else {}
            for rg0 in (u.get("answer_lines"), ae0.get("lines")):
                ans_rows.update(_rows(rg0))
        for i in sorted(ans_rows):
            if "【答案】" in lines[i - 1]:
                ans_nums_cov |= answer_line_nums(lines[i - 1])
        for i, l in enumerate(lines, 1):
            if "【答案】" in l and i not in covered_rows:
                # C-A4 重复答案块放宽:同题答案已在他处圈定 → warning,
                # 不为消灭 issue 逼 LLM 把共享/重复答案切碎(用户裁定 §10.2)。
                if answer_line_nums(l) & ans_nums_cov:
                    warns.append(f"L{i}: 【答案】行未覆盖,同题答案已在他处圈定(重复答案块): {l.strip()[:40]}")
                else:
                    issues.append(f"L{i}: 【答案】行未被任何单元区间覆盖: {l.strip()[:40]}")
        for u in units:
            uid = u.get("unit_id", "?")
            own = {n for n in (u.get("question_numbers") or [])}
            # C-A1 题干区混入未圈定的【答案】行(实测:交大英语题区内联答案块并入 questions_lines)。
            # 题干+答案同行的行内版式因 answer_lines 同时圈定该行,不误伤。
            for role in ("stem_lines", "material_lines", "questions_lines"):
                hit = [i for i in _rows(u.get(role))
                       if "【答案】" in lines[i - 1] and i not in ans_rows]
                if hit:
                    issues.append(f"{uid}: 题干区 L{hit[0]} 混入未圈定的【答案】行: {lines[hit[0]-1].strip()[:40]}")
            # C-A2 答案区混入本题题干标题行(实测:丰台历史 U28 answer_lines 吞入答案区复述的题干)
            for i in _rows(u.get("answer_lines")):
                m = re.match(r"\s*#{1,6}\s*(\d{1,3})\s*[\.．、\s]", lines[i - 1])
                if m and int(m.group(1)) in own and "【答案】" not in lines[i - 1]:
                    issues.append(f"{uid}: 答案区 L{i} 含本题题干标题行: {lines[i-1].strip()[:40]}")
            # C-A3 共享答案区必须显式(实测:101地理整表/综合英语连写串/通州地理连写串):
            # 答案行区内解析出他题号 → 必须 shared=true 且逐题 value,否则 V3 无法定位本题答案。
            ae = u.get("answer_evidence") if isinstance(u.get("answer_evidence"), dict) else {}
            rg = u.get("answer_lines") or ae.get("lines")
            rows = list(_rows(rg))
            if rows:
                txt = "\n".join(lines[i - 1] for i in rows)
                loc = (set(parse_answer_tables(txt)) | set(parse_range_answers(txt))
                       | set(parse_inline_answers(txt)))
                foreign = loc - own
                if foreign:
                    if ae.get("shared") is not True:
                        issues.append(f"{uid}: 答案区含他题答案(题号{sorted(foreign)})但未标 answer_evidence.shared")
                    elif not ae.get("value"):
                        issues.append(f"{uid}: shared 答案区必须给本题明文 value(逐题定位)")
    # G3-B B1（P-10/F-3）：G3 新结构字段校验与 G9-STRUCT 同源共用检查器
    # （json_struct_verify.check_struct_integrity）——issues 升 G9 输入判据，
    # 不是只打日志的建议；新字段禁止 clamp（clamp_intervals 不触碰新字段）。
    _g9 = json_struct_verify.check_struct_integrity(man, n_lines, lines=lines)
    _g9_state = {"structure_contract": _g9["structure_contract"],
                 "status": _g9["status"], "issues": len(_g9["issues"]),
                 "soft": len(_g9["soft"])}
    if _g9["structure_contract"] == "present":
        issues.extend(f"G9-STRUCT: {m}" for m in _g9["issues"])
        warns.extend(f"G9-STRUCT(soft): {m}" for m in _g9["soft"])
    return issues, {"units": len(units), "covered_questions": len({n for _, n in covered}),
                    "covered_sorted": sorted({n for _, n in covered}), "warnings": warns,
                    "g9_struct": _g9_state}


def contamination_report(man, lines):
    """P2.1-e 答案区间污染度量(charter §10.2:只看 contamination 升降,不发明新指标)。

    口径 = validate_manifest 污染族 issue 按形态计数(71/71 人工标注实测三形态):
      stem_has_answer_line       题干区混入未圈定【答案】行(交大英语题区内联答案)
      answer_has_stem_heading    答案区含本题题干标题行(丰台历史答案区复述题干)
      shared_unmarked            共享答案区未标 shared(101地理整表/连写串)
      shared_missing_value       shared 缺逐题明文 value
    """
    issues, _ = validate_manifest(man, len(lines), lines)
    marks = {"stem_has_answer_line": "混入未圈定的【答案】行",
             "answer_has_stem_heading": "含本题题干标题行",
             "shared_unmarked": "但未标 answer_evidence.shared",
             "shared_missing_value": "shared 答案区必须给本题明文 value"}
    counts = {k: 0 for k in marks}
    for it in issues:
        for k, mark in marks.items():
            if mark in it:
                counts[k] += 1
                break
    counts["total"] = sum(counts.values())
    return counts


def span_text(lines, rg):
    if not rg:
        return ""
    return "\n".join(lines[rg[0] - 1: rg[1]])


def compile_slices(lines, man, src_name, src_path, model=DEFAULT_MODEL):
    """确定性编译：行区间 → 切片 md（仅供人工查看的展示视图）。

    原则：标注本身绝不改写/生成题目内容。切片里出现的一切正文都来自源行区间
    的原样回引；程序生成的只有两类：①区标记 ②从共享答案表/区间确定性展开的
    逐题答案值。共享答案表覆盖多个单元时不再整段回引（避免 45 题答案表重复
    45 遍），只给本题答案值 + 源行号引用。
    """
    tbl_ans = parse_answer_tables("\n".join(lines))
    rng_ans = parse_range_answers("\n".join(lines))
    inl_ans = parse_inline_answers("\n".join(lines))
    copies = _divergent_answer_copies(lines, man)
    slices = []
    for ui, u in enumerate(man["units"]):
        out = []
        if u["unit_type"] == "composite_question":
            # 综合题整块一道题：material 嵌套在 questions 内。
            # 切片渲染 questions 时只去掉与 material 重叠的交集（set 差集），
            # material 之前的引导行/子题头与之后的尾段都必须原样回引——
            # 旧实现取 rem_start=max(qs, mat[1]+1) 会吞掉 [qs, mat[0]-1] 前缀
            # （FIDELITY-02 实证 85 行引导行丢失：CHN-02/13/17/24/27、CHM-03 等）。
            out.append("“题干区开始”")
            mat = u.get("material_lines")
            que = u.get("questions_lines")
            if que:
                qs, qe = que
                if mat:
                    ms, me = mat
                    if qs < ms:
                        pe = min(qe, ms - 1)
                        if qs <= pe:
                            out.append(span_text(lines, [qs, pe]))
                    out.append(span_text(lines, mat))
                    suf = max(qs, me + 1)
                    if suf <= qe:
                        out.append(span_text(lines, [suf, qe]))
                else:
                    out.append(span_text(lines, que))
            else:
                out.append(span_text(lines, mat))
            out.append(span_text(lines, u.get("extra_lines")))
            out.append("“题干区结束”")
        else:
            out.append("“题干区开始”")
            out.append(span_text(lines, u.get("stem_lines")))
            out.append(span_text(lines, u.get("options_lines")))
            out.append(span_text(lines, u.get("extra_lines")))
            out.append("“题干区结束”")

        # 答案区：确定性展开的逐题答案值 + 原始答案区间
        # 分节重号卷（选择 1-45 / 填空 1-11）必须先从本单元答案区间内局部取值，
        # 取不到才回退全卷解析，避免跨节串号。
        rg = u.get("answer_lines")
        ans_span = span_text(lines, rg)
        loc_tbl = parse_answer_tables(ans_span) if ans_span else {}
        loc_rng = parse_range_answers(ans_span) if ans_span else {}
        loc_inl = parse_inline_answers(ans_span) if ans_span else {}
        values = {str(n): loc_tbl.get(n) or loc_rng.get(n) or loc_inl.get(n)
                            or tbl_ans.get(n) or rng_ans.get(n) or inl_ans.get(n)
                  for n in u.get("question_numbers", [])}
        values = {k: v for k, v in values.items() if v}
        # 共享判定：答案区间内解析出的题号超出了本单元 → 区间为多单元共享
        # (表格/区间连写/密集连写行 "21\. B 22\. C" 三种实测形态,P2.1-e 扩展)
        loc_nums = set(loc_tbl) | set(loc_rng) | set(loc_inl)
        shared = bool(loc_nums) and not loc_nums <= set(u.get("question_numbers", []))
        out.append("“答案区开始”")
        if values:
            out.append(" ".join(f"{k}.{v}" for k, v in sorted(values.items(), key=lambda x: int(x[0]))))
        if ans_span:
            if shared:
                out.append(f"<!-- 源答案区 L{rg[0]:04d}-L{rg[1]:04d} 为多题共享"
                           f"（答案表/区间连写），已按题号取值，不整段回引 -->")
            else:
                out.append(ans_span)
        # P2.1-c:无独立答案区时,答案证据(type/lines/值原文)如实展示,不生成内容
        ae = u.get("answer_evidence") or {}
        if not ans_span and isinstance(ae, dict) and ae.get("type") not in (None, "absent"):
            ln = ae.get("lines")
            loc = f"L{ln[0]:04d}-L{ln[1]:04d}" if ln else "无行号"
            val = f" 值={ae['value']}" if ae.get("value") else ""
            sh = " shared=true" if ae.get("shared") else ""
            out.append(f"<!-- 答案证据 type={ae.get('type')} {loc}{val}{sh}(源文行区间引用,非生成) -->")
        for ln_no, txt in copies.get(ui, []):
            out.append(f"<!-- 答案区差异副本 L{ln_no:04d}"
                       f"（与正本不一致，原样保留供对照/自愈） -->")
            out.append(txt)
        out.append("“答案区结束”")
        exp = span_text(lines, u.get("explanation_lines"))
        if exp:
            out.append("“详解区开始”")
            out.append(exp)
            out.append("“详解区结束”")
        slices.append("\n".join(out))
    header = (f"<!-- resliced by {model} | source: {src_name} | 展示视图，非批注正文 -->\n")
    return header + "\n\n".join(slices) + "\n", {k: v for k, v in
                                                 {n: (tbl_ans.get(n) or rng_ans.get(n)
                                                      or inl_ans.get(n))
                                                  for n in range(1, 1000)}.items() if v}


def compile_anchor(lines, man, src_name, src_path, model=DEFAULT_MODEL):
    """锚点批注版：源 md 原文逐行不动，只在对应位置插入 META 注释锚点。

    这是批注的本质产物——不改写、不生成任何内容，锚点即切分元数据。
    """
    opens, closes = {}, {}   # 行号 -> [(depth, order, tag)]
    # 嵌套深度：数字小=外层。开锚点升序（外先开），闭锚点降序（内先关）。
    DEPTH = {"unit": 0, "questions": 1, "material": 2,
             "stem": 1, "options": 1, "answer": 1, "explanation": 1, "extra": 1}
    _seq = [0]  # 全局注册序号：同深度同起同止的重叠 span 也按 LIFO（后注册先关）合法嵌套（BUG-10 复审补强）

    def reg(rg, open_tag, close_tag, kind):
        d = DEPTH[kind]
        o = _seq[0]
        _seq[0] += 1
        opens.setdefault(rg[0], []).append((d, o, open_tag))
        closes.setdefault(rg[1], []).append((d, o, close_tag))

    for u in man["units"]:
        uid = u.get("unit_id", "?")
        ut = u.get("unit_type", "?")
        nums = ",".join(str(n) for n in (u.get("question_numbers") or []))
        spans = []
        if ut == "composite_question":
            # 综合题整块一道题：questions 包裹整块（文章+选项），material 嵌套在内指认文章。
            # 完形填空里带空格的文章本身就是题目，故 material ⊂ questions。
            spans = [("material", nums, u.get("material_lines")),
                     ("questions", nums, u.get("questions_lines"))]
        else:
            spans = [("stem", nums, u.get("stem_lines")),
                     ("options", nums, u.get("options_lines"))]
        spans += [("answer", nums, u.get("answer_lines")),
                  ("explanation", nums, u.get("explanation_lines")),
                  ("extra", nums, u.get("extra_lines"))]   # 配图/表格漂移归属
        valid = [(t, n, rg) for t, n, rg in spans if rg]
        if not valid:
            continue
        # unit 包络只圈题干主体（material/stem/options/questions），在题目区就地闭合；
        # 不延伸到答案/详解区（非 question 本身），也不含 extra——
        # extra 是漂移配图的"卫星锚点"，若撑大包络会把相邻题吞进来（如 Q9 图排在 Q11 后，
        # 包络就会套住平级的 Q10/Q11）。extra 靠题号标签单独标注归属即可。
        body = [(t, n, rg) for t, n, rg in valid
                if t not in ("answer", "explanation", "extra")]
        env = body if body else valid
        us = min(rg[0] for _, _, rg in env)
        ue = max(rg[1] for _, _, rg in env)
        reg([us, ue], f"<!-- META:unit:start:{uid} type={ut} q={nums} -->",
            f"<!-- META:unit:end:{uid} -->", "unit")
        for t, n, rg in valid:
            reg(rg, f"<!-- META:{t}:start:{n} -->", f"<!-- META:{t}:end:{n} -->", t)

    # META 版本戳取 manifest 自身的生成版本(重编译旧卷不得洗成当前版本);
    # 新生成卷无 annotation_meta 时落当前 PROMPT_VERSION。
    pv = (man.get("annotation_meta") or {}).get("prompt_version") or PROMPT_VERSION
    out = ["<!-- META:annotation:start -->",
           f"<!-- META:doc:source={src_name}, model={model}, prompt={pv} -->",
           "<!-- META:annotation:end -->"]
    for i, ln in enumerate(lines, 1):
        # 开锚点：unit 先开（外层包络先行）；闭锚点：角色先闭、unit 后关，
        # 开锚点：按深度升序（外层先开）——unit(0) → questions(1) → material(2)
        for d, o, t in sorted(opens.get(i, []), key=lambda x: (x[0], x[1])):
            out.append(t)
        out.append(ln)
        # 闭锚点：按深度降序（内层先关）——material(2) → questions(1) → unit(0)；
        # 同深度按注册序号降序（后注册先关 = LIFO），即使起止行完全相同也合法嵌套（BUG-10）
        for d, o, t in sorted(closes.get(i, []), key=lambda x: (-x[0], -x[1])):
            out.append(t)
    return "\n".join(out) + "\n"


IMG_SRC_RE = re.compile(r'src="([^"]+)"')


def _norm_sim_line(t: str) -> str:
    t = re.sub(r"\s+", "", t)
    for a, b in (("（", "("), ("）", ")"), ("，", ","), ("。", "."), ("．", "."),
                 ("：", ":"), ("；", ";"), ("、", ","), ("“", '"'), ("”", '"'),
                 ("％", "%"), ("＋", "+"), ("－", "-"), ("＝", "="), ("·", "")):
        t = t.replace(a, b)
    # 排版记号归一（非语义）：Unicode 上下标→ASCII、强调/样式包裹展开为内层内容、
    # $/^/_/{}/间距命令剥离——纯排版差异由此归一为完全一致（按去重设计丢弃）
    for a, b in (("₀", "0"), ("₁", "1"), ("₂", "2"), ("₃", "3"), ("₄", "4"),
                 ("₅", "5"), ("₆", "6"), ("₇", "7"), ("₈", "8"), ("₉", "9"),
                 ("⁰", "0"), ("¹", "1"), ("²", "2"), ("³", "3"), ("⁴", "4"),
                 ("⁵", "5"), ("⁶", "6"), ("⁷", "7"), ("⁸", "8"), ("⁹", "9"),
                 ("⁺", "+"), ("⁻", "-")):
        t = t.replace(a, b)
    t = re.sub(r"\\(?:underline|underdot|overline|dot|overset\{[^{}]*\}"
               r"|underset\{[^{}]*\})\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\\(?:mathrm|text|mathbf|mathit|rm|displaystyle|left|right|ce)"
               r"\{([^{}]*)\}", r"\1", t)
    t = re.sub(r"\\(?:quad|qquad|cdot|times|,|;|!| |%|\$)", "", t)
    for ch in ("$", "^", "_", "{", "}", "\\"):
        t = t.replace(ch, "")
    return t


def _copy_coverage(a: str, b: str) -> float:
    """两条源行的归一化重合度 = 匹配块长度/较短行长度。

    =1.0 表示纯冗余副本（按去重设计丢弃）；落在 (低阈值, 1.0) 表示
    副本与正本存在差异——唯一正确内容可能只在副本里（CHM-02 L701 苯胺式、
    CHN-20 L831 引文实证），必须保留可见。
    """
    from difflib import SequenceMatcher
    na, nb = _norm_sim_line(a), _norm_sim_line(b)
    if not na or not nb:
        return 0.0
    matched = sum(bl.size for bl in SequenceMatcher(None, na, nb).get_matching_blocks())
    return matched / min(len(na), len(nb))


# 差异副本判定窗口：重合度过低=非副本（不猜）；≥上限=纯冗余副本（去重设计丢弃）
_COPY_SIM_LOW = 0.62
_COPY_SIM_HIGH = 0.995
_COPY_MIN_NORM_LEN = 12
_QNUM_LINE_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]")
_ANS_SPAN_KEYS = ("answer_lines", "explanation_lines")
_QSIDE_SPAN_KEYS = ("stem_lines", "options_lines", "material_lines", "questions_lines")


def _divergent_answer_copies(lines, man):
    """答案区缝隙中的差异副本 → {unit_index: [(line_no, text)]}。

    只收两类约束同时满足的孤儿行：①位于该单元答案块前缘缝隙（以题号行为锚）
    或该单元答案区间内部缝隙；②与本单元题目区某行重合度落在差异窗口内，
    且对该单元的重合度不低于对其他任何单元。仅在切片展示视图原样回引；
    manifest 区间不动（不重猜人工审核结构）。
    """
    units = man.get("units", [])
    n_lines = len(lines)
    covered = set()
    qside = []   # [(unit_idx, [(line_no, text)])]
    ans_rg = []  # [(unit_idx, [(start, end)])]
    for i, u in enumerate(units):
        qs = []
        for k in _QSIDE_SPAN_KEYS:
            rg = u.get(k)
            if rg:
                for ln in range(rg[0], rg[1] + 1):
                    covered.add(ln)
                    if ln <= n_lines:
                        qs.append((ln, lines[ln - 1]))
        qside.append((i, qs))
        ars = [u.get(k) for k in _ANS_SPAN_KEYS if u.get(k)]
        ans_rg.append((i, ars))

    def is_orphan_range(lo, hi):
        return all(ln not in covered for ln in range(lo, hi + 1))

    # 每单元候选孤儿窗口
    windows = {}  # unit_idx -> set(line_no)
    for i, ars in ans_rg:
        if not ars:
            continue
        wins = set()
        first_start = min(a[0] for a in ars)
        # ①答案块前缘缝隙：上一块覆盖终点 → first_start-1，锚定题号行起
        prev_end = 0
        for ln in covered:
            if ln < first_start and ln > prev_end:
                prev_end = ln
        if prev_end + 1 <= first_start - 1 and is_orphan_range(prev_end + 1, first_start - 1):
            nums = {str(n) for n in (units[i].get("question_numbers") or [])}
            anchor = None
            for ln in range(prev_end + 1, first_start):
                m = _QNUM_LINE_RE.match(lines[ln - 1])
                if m and m.group(1) in nums:
                    anchor = ln
                    break
            if anchor:
                wins.update(range(anchor, first_start))
        # ②单元自身答案区间内部缝隙
        srs = sorted({(a[0], a[1]) for a in ars})
        for (s1, e1), (s2, e2) in zip(srs, srs[1:]):
            if e1 + 1 <= s2 - 1 and is_orphan_range(e1 + 1, s2 - 1):
                wins.update(range(e1 + 1, s2))
        if wins:
            windows[i] = wins

    out = {}
    for i, wins in windows.items():
        for ln in sorted(wins):
            txt = lines[ln - 1]
            # HTML 行（img/div/table）不参与文本差异副本匹配：div 样板会造成
            # 假高重合；图片分歧属资产轨道（image_assets/artifact_path）
            if txt.lstrip().startswith("<"):
                continue
            if len(_norm_sim_line(txt)) < _COPY_MIN_NORM_LEN:
                continue
            best = (0.0, None)
            for j, qs in qside:
                for _, qt in qs:
                    if qt.lstrip().startswith("<"):
                        continue
                    c = _copy_coverage(txt, qt)
                    if c > best[0]:
                        best = (c, j)
            c, j = best
            if not (_COPY_SIM_LOW <= c <= _COPY_SIM_HIGH):
                continue
            if j != i:
                continue  # 只保留归属于本单元的差异副本，保守跳过跨单元近似
            out.setdefault(i, []).append((ln, txt))
    return out


def _rewrite_img_srcs(md_text, assets):
    """切片展示视图 img src 重定位到 manifest.artifact_path（CHM-05 补救：
    按交付布局 _imgs/<basename> 相对切片文件即可解析）。annotated/IR 保持
    原样（契约：figure 引用按行锚+相对路径原样搬运）。
    """
    mapping = {}
    for a in assets:
        if a.get("resolved") and a.get("artifact_path"):
            mapping[a["src"]] = a["artifact_path"]
    if not mapping:
        return md_text

    def repl(m):
        s = m.group(1)
        return f'src="{mapping.get(s, s)}"'

    return re.sub(r'src="([^"]+)"', repl, md_text)


def package_image_assets(src_path, out_dir, lines):
    """Phase C O1：把源 md 引用的图像实体打进 artifact（out_dir/_imgs）。

    路径解析顺序：源 md 相对 → SRC_ROOT/Ocr-markdown 相对（打包后 md 被移位时）。
    只收录**可解析实体**；找不到文件时记 resolved=false，禁止生成悬空 figure_ref。
    返回 image_assets 清单（src / 行号 / artifact_path / sha256）。
    """
    if src_path is None:
        return []
    src_dir = Path(src_path).parent
    search_roots = [src_dir]
    for extra in (SRC_ROOT, SRC_ROOT.parent):
        if extra not in search_roots:
            search_roots.append(extra)

    def _resolve(src: str) -> Path | None:
        norm = str(src).replace("\\", "/")
        # 1) 相对源 md / SRC_ROOT 原样
        for root in search_roots:
            cand = (root / src).resolve()
            if cand.is_file():
                return cand
        # 2) 打包后 md 移位：从 `_imgs/` 起拼到 SRC_ROOT（真实资源在
        #    Ocr-markdown/_imgs/…，md 内写的是 ../../_imgs/…）
        marker = "_imgs/"
        if marker in norm:
            tail = norm.split(marker, 1)[1]
            for root in search_roots:
                cand = (root / "_imgs" / tail).resolve()
                if cand.is_file():
                    return cand
        return None

    assets = []
    seen = {}
    for i, line in enumerate(lines, 1):
        for src in IMG_SRC_RE.findall(line):
            if not src or src.startswith(("http://", "https://", "data:")):
                continue
            abs_src = _resolve(src)
            if abs_src is None:
                assets.append(
                    {"src": src, "line_no": i, "resolved": False,
                     "reason": "file_not_found"}
                )
                continue
            rel_name = Path(src).name
            dest_dir = Path(out_dir) / "_imgs"
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / rel_name
            src_hash = hashlib.sha256(abs_src.read_bytes()).hexdigest()
            if str(dest) in seen:
                # 同一 artifact 文件名：允许同一源重复引用（去重）
                if seen[str(dest)]["sha256"] != src_hash:
                    # 不同源实体同 basename 且内容不同 — 禁止静默合并
                    assets.append(
                        {
                            "src": src,
                            "line_no": i,
                            "resolved": False,
                            "reason": "basename_collision",
                            "conflict_with": seen[str(dest)].get("first_src"),
                            "existing_sha256": seen[str(dest)]["sha256"],
                            "incoming_sha256": src_hash,
                        }
                    )
                    continue
            else:
                # 缺陷2修复：目标已存在时若字节不同则刷新，禁止沿用旧文件
                if dest.exists():
                    dest_hash = hashlib.sha256(dest.read_bytes()).hexdigest()
                    if dest_hash != src_hash:
                        shutil.copy2(abs_src, dest)
                else:
                    shutil.copy2(abs_src, dest)
                seen[str(dest)] = {
                    "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
                    "first_src": src,
                }
            assets.append(
                {
                    "src": src,
                    "line_no": i,
                    "resolved": True,
                    "resolved_from": str(abs_src),
                    "artifact_path": f"_imgs/{rel_name}",
                    "sha256": seen[str(dest)]["sha256"],
                    "bytes": dest.stat().st_size,
                }
            )
    return assets


def _resume_can_skip(manifest_path: Path, src_path: Path) -> tuple[bool, str]:
    """E-1 残留防线（Owner 2026-11-15）：--resume 三条件同时成立才可跳过。

    (1) manifest 存在且可解析（崩溃半截文件不算）；
    (2) annotation_meta.json_struct_verification.verdict == "PASS"；
    (3) source_content_sha256 == 当前源 md 字节哈希。
    返回 (can_skip, reason)。任一不满足 → 重跑，不把旧产物当本轮结果。
    """
    if not manifest_path.is_file():
        return False, "no manifest"
    try:
        man = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as e:
        return False, f"manifest unreadable/corrupt ({type(e).__name__})"
    verdict = ((man.get("annotation_meta") or {})
               .get("json_struct_verification") or {}).get("verdict")
    if verdict != "PASS":
        return False, f"gate verdict={verdict!r} != 'PASS'"
    try:
        cur = hashlib.sha256(Path(src_path).read_bytes()).hexdigest()
    except Exception as e:
        return False, f"source unreadable ({type(e).__name__})"
    if (man.get("source_content_sha256") or "") != cur:
        return False, "source_content_sha256 mismatch (source changed)"
    return True, "ok"


def _quarantine_stale_manifest(out_dir: Path, stem: str) -> bool:
    """E-1 残留处理：失败卷输出目录中的旧 manifest 改名隔离（保留字节、不删除、
    不触其他 run），防止被误当本次成功产物，也防止 --resume 据旧文件误跳过。"""
    mf = out_dir / f"{stem}.manifest.json"
    if not mf.is_file():
        return False
    ts = time.strftime("%Y%m%d-%H%M%S")
    mf.rename(out_dir / f"{stem}.manifest.json.superseded-gatefail-{ts}")
    return True


def _record_gate_failure(out_dir: Path, src_path: Path, gate: dict) -> Path:
    """失败卷明确失败状态（不能只靠 manifest 是否存在判断）。

    Owner 口径：写 ``{stem}.gate.json``（run_id + verdict + 原因）供清单/续跑
    判定；不删不覆盖历史 run 的文件（本轮诊断按时间戳命名留痕）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    run_id = f"{out_dir.name}-{ts}-pid{os.getpid()}"
    reason = "; ".join(c.get("detail", "") for c in gate.get("checks", [])
                       if c.get("status") == "fail")
    p = out_dir / f"{src_path.stem}.gate.json"
    record = {
        "run_id": run_id,
        "verdict": gate.get("verdict"),
        "reason": reason,
        "source_file": str(src_path),
        "failed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "gate": gate,
        "note": ("E-1 阻断：正式 Manifest 未生成；目录内陈旧 manifest 已改名 "
                 ".superseded-gatefail-*；本卷不得进入 G2-B 输入清单"),
    }
    if p.is_file():
        # 不覆盖历史诊断：旧记录按时间戳留档
        p.rename(out_dir / f"{src_path.stem}.gate-{ts}-prev.json")
    p.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def write_outputs(out_dir, stem, lines, man, issues, summary, src_name, src_path,
                  model=DEFAULT_MODEL):
    """三产出：① manifest JSON（无正文）② 锚点批注版源 md（本质产物）
    ③ 切片 md（人工查看的展示视图）。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    anchor = compile_anchor(lines, man, src_name, src_path, model=model)
    (out_dir / f"{stem}.annotated.md").write_text(anchor, encoding="utf-8")
    md, _ = compile_slices(lines, man, src_name, src_path, model=model)
    # Phase C O1：图像实体随 artifact 交付（只记可解析文件，禁悬空 figure_ref）
    assets = package_image_assets(src_path, out_dir, lines)
    # CHM-05：切片展示视图按 artifact_path 重定位引用（相对切片文件可解析）；
    # annotated/IR 原文逐行不动（figure 引用原样搬运契约）。
    md = _rewrite_img_srcs(md, assets)
    (out_dir / f"{stem}.md").write_text(md, encoding="utf-8")
    manifest = {
        "source_file": str(src_path),
        "model": model,
        "annotation_meta": {"prompt_version":
                            (man.get("annotation_meta") or {}).get("prompt_version")
                            or PROMPT_VERSION,
                            "validation_issues": issues,
                            "warnings": summary.get("warnings", [])},
        "units": man["units"],
    }
    # G2-A 方案 A：JSON 证据指针随 annotation_meta 透传（只追加既有键，不改结构）。
    _je = (man.get("annotation_meta") or {}).get("json_evidence")
    if _je is not None:
        manifest["annotation_meta"]["json_evidence"] = _je
    _jv = (man.get("annotation_meta") or {}).get("json_struct_verification")
    if _jv is not None:
        manifest["annotation_meta"]["json_struct_verification"] = _jv
    _il = (man.get("annotation_meta") or {}).get("image_layout")
    if _il is not None:
        manifest["annotation_meta"]["image_layout"] = _il
    # Learning-record admission metadata is a consumer profile attached to the
    # same formal manifest; preserve it across the output rebuild.
    for _key in ("learning_record", "llm_reply_reuse"):
        _val = (man.get("annotation_meta") or {}).get(_key)
        if _val is not None:
            manifest["annotation_meta"][_key] = _val
    # Identity v2: source_content_sha256 = SHA256(source md raw bytes).
    # Contract: PREPROCESSING-V3-CONTRACT-v0.2-DRAFT §0.1 ① — path is locator only.
    if src_path is not None and Path(src_path).is_file():
        manifest["source_content_sha256"] = hashlib.sha256(
            Path(src_path).read_bytes()).hexdigest()
    # QuestionIdentity v2(R34):身份字段随 manifest 落盘,write_outputs
    # 不得自组装丢弃(否则回填/校验建立的身份在重编译时被静默洗掉)。
    for k in ("identity_version", "sections", "source_content_sha256"):
        if k in man:
            manifest[k] = man[k]
    # T20BF-CLOSURE: Producer provenance / original-identity fields must
    # survive recompile. write_outputs rebuilds locators only (source_file,
    # image_assets, grade/subject). original_file / original_sha256 /
    # t179_* lineage stay byte-identical to the Producer declaration —
    # original_sha256 is the V3 documents identity domain and is verified in
    # preprocessing_import._verify_package_identity (missing → check skipped).
    _REBUILT = {
        "source_file", "model", "annotation_meta", "units",
        "source_content_sha256", "identity_version", "sections",
        "grade", "subject", "grade_source", "image_assets",
    }
    for k, v in man.items():
        if k not in _REBUILT:
            manifest[k] = v
    # grade/subject（Owner 定稿 + P2）：路径映射，不进身份 hash。
    # 非 None 已有值 → 保留；显式 None 或缺失 → 从规范化相对路径推导。
    # 推导只用 rel_out(src_path, SRC_ROOT)，不解析 manifest.source_file 字符串。
    rel = rel_out(Path(src_path), SRC_ROOT) if src_path else Path(f"{stem}.md")
    derived_grade, derived_subject, derived_source = grade_subject_from_rel_path(rel)
    for key, derived in (("grade", derived_grade),
                         ("subject", derived_subject),
                         ("grade_source", derived_source)):
        existing = man.get(key)
        manifest[key] = existing if existing is not None else derived
    # Phase C O1：图像实体随 artifact 交付（只记可解析文件，禁悬空 figure_ref）
    manifest["image_assets"] = assets
    # E-1 残留防线：临时文件 + 原子替换——防崩溃半截文件被 exists()/resume 采信。
    _mf_final = out_dir / f"{stem}.manifest.json"
    _mf_tmp = out_dir / f"{stem}.manifest.json.tmp-{os.getpid()}"
    _mf_tmp.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1),
        encoding="utf-8", newline="\n")
    os.replace(_mf_tmp, _mf_final)


#: answers[] 合法枚举（4d 契约；校验只查结构，不做语义改写）
_ANS_FORMS = {"verbatim", "compressed", "combined", "descriptive"}
_ANS_REGIONS = {"answer_area", "answer_table", "explanation_area",
                "stem_area", "material", "unknown"}
_ANS_STATUS = {"resolved", "disputed", "missing", "unattributed"}
_ANS_MISSING_REASONS = {"extraction_gap", "source_not_provided"}
_SLOT_ID_RE = re.compile(r"^.+#\d+$")


def _validate_answer_items(man: dict, n_lines: int) -> list:
    """QCORE-ANSWER-FIDELITY-02：answers[]/answer_conflicts 结构校验（确定性）。

    只校验：字段齐全、枚举合法、行号在界、slot 形态、disputed 与 conflicts 呼应、
    asset_ref 与 value_text 互斥。不改写、不补全、不猜归属。
    """
    problems = []
    for u in man.get("units", []):
        uid = u.get("unit_id", "?")
        items = u.get("answers")
        conflicts = u.get("answer_conflicts")
        ev = u.get("answer_evidence") or {}
        if items is None:
            problems.append(f"{uid}: 缺 answers 数组（4d 必填）")
            continue
        if not isinstance(items, list):
            problems.append(f"{uid}: answers 非数组")
            continue
        if conflicts is None:
            problems.append(f"{uid}: 缺 answer_conflicts 数组（无冲突时为 []）")
            continue
        # 答案证据声明有值但 answers 为空 → 覆盖缺口（warning 语义由上层归类）
        if not items and ev.get("value"):
            problems.append(f"{uid}: answer_evidence.value 有值但 answers=[]（答案全集缺口）")
        for i, it in enumerate(items):
            tag = f"{uid}.answers[{i}]"
            if not isinstance(it, dict):
                problems.append(f"{tag}: 非对象")
                continue
            for k in ("sub_label", "slot_id", "value_text", "asset_ref", "form",
                      "source_region", "evidence_lines", "status", "missing_reason"):
                if k not in it:
                    problems.append(f"{tag}: 缺字段 {k}")
            if it.get("form") not in _ANS_FORMS:
                problems.append(f"{tag}: form 非法 {it.get('form')!r}")
            if it.get("source_region") not in _ANS_REGIONS:
                problems.append(f"{tag}: source_region 非法 {it.get('source_region')!r}")
            if it.get("status") not in _ANS_STATUS:
                problems.append(f"{tag}: status 非法 {it.get('status')!r}")
            mr = it.get("missing_reason")
            if mr is not None and mr not in _ANS_MISSING_REASONS:
                problems.append(f"{tag}: missing_reason 非法 {mr!r}")
            sid = it.get("slot_id")
            if sid is not None and not _SLOT_ID_RE.match(str(sid)):
                problems.append(f"{tag}: slot_id 形态非法 {sid!r}（应为 '<槽>#<序号>'）")
            el = it.get("evidence_lines")
            if el is not None:
                if (not isinstance(el, list) or len(el) != 2
                        or not all(isinstance(x, int) for x in el)
                        or el[0] < 1 or el[1] > n_lines or el[1] < el[0]):
                    problems.append(f"{tag}: evidence_lines 越界/形态非法 {el!r}")
            if it.get("asset_ref") and it.get("value_text") and it.get("form") != "combined":
                problems.append(f"{tag}: asset_ref 与 value_text 不得同时非空"
                                "（form=combined 的文字+图片混合答案除外）")
            if it.get("status") == "disputed":
                if it.get("value_text"):
                    problems.append(f"{tag}: disputed 条目 value_text 必须为 null（不选边）")
        # conflicts 结构
        for j, c in enumerate(conflicts if isinstance(conflicts, list) else []):
            tag = f"{uid}.answer_conflicts[{j}]"
            if not isinstance(c, dict) or not isinstance(c.get("versions"), list) or len(c["versions"]) < 2:
                problems.append(f"{tag}: versions 必须为 ≥2 条的数组")
                continue
            for v in c["versions"]:
                el = v.get("evidence_lines")
                if el is not None and (not isinstance(el, list) or len(el) != 2
                                       or el[0] < 1 or el[1] > n_lines):
                    problems.append(f"{tag}: versions.evidence_lines 越界 {el!r}")
                if v.get("source_region") not in _ANS_REGIONS:
                    problems.append(f"{tag}: versions.source_region 非法 {v.get('source_region')!r}")
    return problems


def _save_llm_trace(src_path: Path, attempt_no: int, prompt: str, reply: str,
                    usage: dict, ok: bool, err: str | None = None) -> Path:
    """QCORE-ANSWER-FIDELITY-02 G：每次 LLM 调用必落审计痕迹（不再只存失败回复）。

    落盘内容：原始回复全文、prompt 全文与哈希、prompt_version、模型名、usage、
    解析成败与错误、生成时 pipeline 代码 SHA-256。**绝不落 api_key**。
    输出目录 = OUT_ROOT/_llm_raw/（随本轮运行目录隔离）。
    文件名含时间戳（<stem>.<ts>.attemptN），重跑不覆盖历史痕迹。
    """
    trace_dir = OUT_ROOT / "_llm_raw"
    trace_dir.mkdir(parents=True, exist_ok=True)
    try:
        cfg_model = load_cfg().get("model")
    except Exception:
        cfg_model = model_tag()
    stem = src_path.stem
    ts = time.strftime("%Y%m%d-%H%M%S")
    reply_path = trace_dir / f"{stem}.{ts}.attempt{attempt_no}.reply.txt"
    reply_path.write_text(reply, encoding="utf-8")
    prompt_path = trace_dir / f"{stem}.{ts}.attempt{attempt_no}.prompt.txt"
    prompt_path.write_text(prompt, encoding="utf-8")
    try:
        pipeline_sha256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    except Exception:
        pipeline_sha256 = None
    meta = {
        "source_file": src_path.name,
        "attempt": attempt_no,
        "prompt_version": PROMPT_VERSION,
        "model": cfg_model,
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_chars": len(prompt),
        "prompt_path": prompt_path.name,
        "pipeline_sha256": pipeline_sha256,
        "reply_chars": len(reply),
        "usage": usage or {},
        "json_extract_ok": ok,
        "json_extract_error": err,
        "reply_path": reply_path.name,
        "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    meta_path = trace_dir / f"{stem}.{ts}.attempt{attempt_no}.meta.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta_path


_IMG_BOX_RE = re.compile(
    r"img_in_(?:image|chart|table|formula)_box_(\d+)_(\d+)_(\d+)_(\d+)")


def annotate_img_boxes(text: str) -> str:
    """QCORE-ANSWER-FIDELITY-02：给图片行注入版面坐标（确定性输入增强）。

    图像文件名内嵌布局框 (x0_y0_x1_y1)；md 以 ``---`` 分页。注入
    ``〔p<页> box x0,y0-x1,y1〕`` 供 LLM 做版面归属判断（不改图、不改文）。
    """
    out = []
    page = 1
    for ln in text.splitlines():
        if ln.strip() == "---":
            page += 1
            out.append(ln)
            continue
        m = _IMG_BOX_RE.search(ln)
        if m and "〔p" not in ln:
            x0, y0, x1, y1 = (int(g) for g in m.groups())
            ln = ln + f" 〔p{page} box {x0},{y0}-{x1},{y1}〕"
        out.append(ln)
    return "\n".join(out)


def _cached_llm_reply(stem: str, prompt: str):
    """Return (reply, usage, path) from an earlier run with the same prompt.

    Only used when ``RESLICE_REUSE_REPLIES=1`` for isolated re-processing.
    The prompt SHA is checked so a changed prompt can never silently reuse a
    stale answer.
    """
    roots = [x for x in (os.environ.get("RESLICE_REPLY_DIRS") or "").split(os.pathsep) if x.strip()]
    if not roots:
        return None
    wanted = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    candidates = []
    for raw in roots:
        root = Path(raw)
        raw_dirs = [root / "_llm_raw"] if (root / "_llm_raw").is_dir() else [root]
        for raw_dir in raw_dirs:
            for meta_path in raw_dir.glob(f"{stem}.*.meta.json"):
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if (meta.get("prompt_sha256") == wanted
                        and meta.get("json_extract_ok") is True):
                    reply_rel = meta.get("reply_path")
                    reply_path = raw_dir / str(reply_rel) if reply_rel else None
                    if reply_path and reply_path.is_file():
                        candidates.append((reply_path.stat().st_mtime, reply_path, meta))
    if not candidates:
        return None
    _mtime, reply_path, meta = sorted(candidates, key=lambda x: x[0], reverse=True)[0]
    return (
        reply_path.read_text(encoding="utf-8", errors="replace"),
        dict(meta.get("usage") or {}),
        reply_path,
    )


def _annotate_learning_record(man: dict, gate: dict, issues: list) -> None:
    """Preserve QCore gate result while exposing per-unit learning-record status.

    DT learning records are not admitted by QCore's strict gate. The extraction
    profile records real structural failures and QCore-advisory flags separately
    so the learning-record importer can keep reliable units and mark the rest
    for review, without pretending the formal gate passed.
    """
    advisory_ids = {"G8_volume_reliability", "C2_sub_question_gap"}
    checks = gate.get("checks") or []
    blocking = [
        c for c in checks
        if c.get("status") == "fail" and c.get("id") not in advisory_ids
    ]
    unit_flags = {}
    for uid, flag in (gate.get("unit_flags") or {}).items():
        if isinstance(flag, dict):
            unit_flags[uid] = {
                "reliable": flag.get("reliable", False),
                "reasons": list(flag.get("reasons") or []),
            }
    # G9 issues name a specific unit prefix (e.g. ``U14/S2: ...``); they are
    # not always repeated in unit_flags. Attach them so the importer can block
    # only those units rather than the whole paper.
    g9_issues = []
    g9 = gate.get("g9_struct")
    if isinstance(g9, dict):
        g9_issues.extend(str(x) for x in (g9.get("issues") or []))
        g9_issues.extend(str(x) for x in (g9.get("soft") or []))
    for issue in g9_issues:
        match = re.match(r"([A-Za-z0-9_]+)(?:/|:)", issue)
        if not match:
            continue
        uid = match.group(1)
        slot = unit_flags.setdefault(uid, {"reliable": False, "reasons": []})
        slot["reliable"] = False
        slot["reasons"].append(issue)
    for unit in man.get("units") or []:
        uid = unit.get("unit_id")
        reasons = list((unit_flags.get(uid) or {}).get("reasons") or [])
        status = "ok"
        if reasons:
            severe = re.compile(
                r"malformed|结构缺陷|unit_type=unknown|答案区|intersect|contain|"
                r"不合法|G9|outside|越界|重叠",
                re.I,
            )
            status = "blocked" if any(severe.search(r) for r in reasons) else "needs_review"
        unit["learning_record"] = {"status": status, "reasons": reasons}
    man.setdefault("annotation_meta", {})["learning_record"] = {
        "consumer": "learning_record",
        "extraction_verdict": "needs_review" if blocking else "pass",
        "formal_admission": gate.get("verdict") == "PASS",
        "formal_verdict": gate.get("verdict"),
        "blocking_checks": [
            {"id": c.get("id"), "detail": c.get("detail")} for c in blocking
        ],
        "advisory_checks": [
            {"id": c.get("id"), "status": c.get("status"), "detail": c.get("detail")}
            for c in checks if c.get("id") in advisory_ids
        ],
        "unit_flags": unit_flags,
    }


def process_file(src_path: Path, log):
    text = src_path.read_text(encoding="utf-8", errors="replace")
    # 去掉 v6 META 标记（如果源是 v6 的话）；正源无标记
    text = re.sub(r"<!--\s*META:[^>]*-->\n?", "", text)
    # G2-A 方案 A（Owner 2026-11-15 裁决）：生成期双源——确定性 JSON 证据映射
    # 注入行级证据列（〔j pN bID box …〕）供结构判断；同目录 *.ocr_raw.jsonl
    # 缺失即 fail-closed（§13.3：生成期不得只消费 Markdown）。
    jsonl_path = src_path.parent / f"{src_path.stem}.ocr_raw.jsonl"
    if not jsonl_path.is_file():
        raise FileNotFoundError(
            f"OCR-JSON 缺失：{jsonl_path} —— 生成期双源前置不成立（G2-A §13.3 fail-closed）")
    ev_map = json_evidence_map.build_line_evidence(text, jsonl_path)
    # QCORE-OCR-EXTRACTION-FIDELITY-01：同时消费 JSON 的 block_bbox/
    # block_label/block_order/markdown.images，记录图-文行内关系与显式风险。
    # 只读证据；不移动 Markdown 行、不重画图、不改源。
    layout_ev = ocr_layout.build_layout_evidence(text, jsonl_path)
    # 证据列只进 prompt（LLM 结构判断依据），不进输出产物——C8"批注不动源
    # 内容"原则：annotated.md/切片/manifest 文本与源逐行一致；两版行号同源。
    # 图片坐标也必须只进入 prompt；把 〔p..box..〕 写进 lines 会让输出版源文
    # 与原始 OCR markdown 不一致（C8）。
    source_text = text
    prompt_text = annotate_img_boxes(source_text)
    prompt_text = json_evidence_map.annotate_json_evidence(prompt_text, ev_map)
    prompt_text = ocr_layout.annotate_layout_evidence(prompt_text, layout_ev)
    lines, _n = number_lines(source_text)
    _, numbered = number_lines(prompt_text)
    doc_meta = ""
    prompt = build_prompt(doc_meta, numbered)
    log(f"[{src_path.name}] {len(lines)} 行, prompt {len(prompt)} 字")

    t0 = time.time()
    consumer = (os.environ.get("RESLICE_CONSUMER") or "qcore_formal").strip().lower()
    if consumer not in {"qcore_formal", "learning_record"}:
        raise ValueError(f"unknown RESLICE_CONSUMER: {consumer!r}")
    # JSON 解析失败 → 重调 LLM（共 3 次尝试）；网络类重试已在 call_llm 内
    man, usage = None, {}
    last_exc = None
    reply_source = ""
    for attempt in range(3):
        reply = None
        u2: dict = {}
        if os.environ.get("RESLICE_REUSE_REPLIES", "").strip() in {"1", "true", "yes"}:
            cached = _cached_llm_reply(src_path.stem, prompt)
            if cached is not None:
                reply, u2, cache_path = cached
                reply_source = str(cache_path)
                log(f"[{src_path.name}] reuse cached LLM reply: {cache_path.name}")
        if reply is None:
            reply, u2 = call_llm(prompt)
        # R4 复审：重试时 token 累加计账（覆盖会漏掉失败那次的成本）
        usage["prompt_tokens"] = (usage.get("prompt_tokens") or 0) + (u2.get("prompt_tokens") or 0)
        usage["completion_tokens"] = (usage.get("completion_tokens") or 0) + (u2.get("completion_tokens") or 0)
        try:
            man = extract_json(reply)
            _save_llm_trace(src_path, attempt + 1, prompt, reply, u2, ok=True)
            break
        except Exception as e:
            last_exc = e
            _save_llm_trace(src_path, attempt + 1, prompt, reply, u2, ok=False, err=str(e))
            dbg = Path(os.environ.get("RESLICE_DEBUG_DIR", str(ROOT / "logs/reslice_debug")))
            dbg.mkdir(parents=True, exist_ok=True)
            (dbg / f"{src_path.stem}.reply.attempt{attempt+1}.txt").write_text(reply, encoding="utf-8")
            log(f"[{src_path.name}] JSON 提取失败(尝试{attempt+1}): {e}")
    if man is None:
        raise RuntimeError(f"JSON 提取失败(3次均失败): {last_exc}")
    elapsed = time.time() - t0

    # TASK-QCC-ANSWER-SEMANTICS-1：LLM 语义完整性声明在 fixer 触碰前快照。
    _snapshot_llm_semantic_completeness(man)

    # 确定性兜底：无题号单元（多为卷末作文）按全卷顺序顺延补号
    used = {n for u in man.get("units", []) for n in (u.get("question_numbers") or [])}
    nxt = (max(used) + 1) if used else 1
    fix_notes = []
    for u in man.get("units", []):
        if not u.get("question_numbers"):
            u["question_numbers"] = [nxt]
            fix_notes.append(f"{u.get('unit_id')}: 原缺题号，自动补 {nxt}")
            nxt += 1
    # 确定性兜底：行号越界截断 + 倒置归一化（逻辑见 clamp_intervals，可单测）
    fix_notes.extend(clamp_intervals(man, len(lines)))

    # Option span expansion: options_lines range → per-option label spans.
    # Source-grounded detection (no fabrication): labels must appear as markers
    # in the source text within the declared options region.
    fix_notes.extend(_expand_option_spans(man, lines))
    # Composite options transport: choice-type composite units whose questions
    # region carries A/B/C/D markers but whose manifest omitted options.
    fix_notes.extend(_expand_composite_option_spans(man, lines))
    # PHY Q16: image+letter options (bare <div>A</div> after <img>).
    fix_notes.extend(_expand_image_letter_option_spans(man, lines))
    # BIO Q30: stem-referenced table left out of stem_lines.
    fix_notes.extend(_expand_orphan_table_into_stem(man, lines))
    # T17: unique inline answer marker (故选：D) → v2.7 answer_evidence.
    # v2.1-era LLM dumped solution blocks into answer_lines without evidence.
    fix_notes.extend(_normalize_inline_answer_evidence(man, lines))
    # T20BF 主线：共享答案表 → answer_evidence(type=answer_table)。
    fix_notes.extend(_normalize_answer_table_evidence(man, lines))
    # T20-BF: declare answer_completeness (full|partial|unknown) for every unit.
    fix_notes.extend(_assign_answer_completeness(man, lines))
    # R-02（QCORE-PREPROCESSING-LLM-FIDELITY-01）：答案值源文绑定——
    # canonical=按封闭规则从 evidence_lines 抽取的源文；模型声明降级 model_value_text。
    fix_notes.extend(answer_binding.bind_answers(man, lines))
    # Identity v2 must carry sections + unit.section_ref; V3 resolver/QC uses
    # them to anchor a unit to its source section. Do not leave a v2 manifest
    # that only declares the version number.
    import question_identity as _question_identity  # noqa: PLC0415
    _question_identity.assign_identity(man, lines)

    issues, summary = validate_manifest(man, len(lines), lines)
    issues.extend(_validate_answer_items(man, len(lines)))
    # R-02 mismatch 必须显性化（不静默）：逐条入 issues，canonical 已由绑定决定
    for _u in man.get("units", []):
        for _it in _u.get("answers") or []:
            _b = (_it or {}).get("value_binding") or {}
            if _b.get("mismatch_class"):
                issues.append(f"{_u.get('unit_id')}: R02-BIND mismatch "
                              f"{_b['mismatch_class']} tier={_b.get('tier')}")
    summary.setdefault("warnings", []).extend(fix_notes)
    # Identity v2: fresh formal pipeline output carries identity_version = 2.
    if "identity_version" not in man:
        man["identity_version"] = 2
    # G2-A 方案 A：JSON 证据指针入 annotation_meta（仅来源定位，不复制 OCR 原文）。
    man.setdefault("annotation_meta", {})
    man["annotation_meta"]["json_evidence"] = {
        "map_sha256": json_evidence_map.evidence_digest(ev_map),
        "jsonl_file": jsonl_path.name,
        "page_count_md": ev_map["page_count_md"],
        "page_count_json": ev_map["page_count_json"],
        "page_split_consistent": ev_map["page_split_consistent"],
        "match_counts": ev_map["match_counts"],
        "unmapped_lines": ev_map["unmapped_lines"],
        "unmapped_blocks": ev_map["unmapped_blocks"],
        "evidence_marker_count": numbered.count("〔j p"),
        "units": json_evidence_map.unit_evidence_pointers(ev_map, man.get("units", [])),
        "md_sha256": hashlib.sha256(Path(src_path).read_bytes()).hexdigest(),
        "json_sha256": hashlib.sha256(jsonl_path.read_bytes()).hexdigest(),
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
    }
    # QCORE-OCR-EXTRACTION-FIDELITY-01：图位证据 + 显式风险入 Manifest；
    # 下游可审计，不改变已有 unit/文本/答案结构。
    man["annotation_meta"]["image_layout"] = {
        "digest": ocr_layout.layout_digest(layout_ev),
        "summary": layout_ev["summary"],
        "risks": layout_ev["risks"],
        "placements": layout_ev["placements"],
        "multi_image_groups": layout_ev["multi_image_groups"],
    }
    # G2-A 方案 A + E-1（Owner 2026-11-15 裁决）：生成后强制门禁。
    # FAIL → 真阻断：不写正式 Manifest、不正常返回；诊断落 *.gate_failure.json，
    # 目录内陈旧 manifest 改名 .superseded-gatefail-*（防误判/防 resume 误跳过）。
    _gate = json_struct_verify.run_generation_gate(
        man=man, ev_map=ev_map, md_text=text, jsonl_path=jsonl_path,
        recorded=man["annotation_meta"]["json_evidence"],
        prompt_text=numbered, mode="generation")
    if _gate["verdict"] == "FAIL" and consumer != "learning_record":
        _out_dir = OUT_ROOT / rel_out(src_path, SRC_ROOT).parent
        _diag = _record_gate_failure(_out_dir, src_path, _gate)
        _quarantine_stale_manifest(_out_dir, src_path.stem)
        raise GenerationGateError(
            f"{src_path.name}: JSON 双源门禁 FAIL，正式 Manifest 已阻断（不得进 G2-B）；"
            f"诊断 {_diag.name}")
    man["annotation_meta"]["json_struct_verification"] = _gate
    if reply_source:
        man["annotation_meta"]["llm_reply_reuse"] = {"source": reply_source}
    if consumer == "learning_record":
        _annotate_learning_record(man, _gate, issues)
    summary["json_struct_gate"] = _gate["verdict"]
    log(f"[{src_path.name}] units={summary['units']} 覆盖题号={summary['covered_questions']} "
        f"校验问题={len(issues)} 警告={len(summary.get('warnings', []))}")
    for i in issues[:10]:
        log(f"    ! {i}")
    for w in summary.get("warnings", [])[:10]:
        log(f"    ~ {w}")

    rel = rel_out(src_path, SRC_ROOT)
    write_outputs(OUT_ROOT / rel.parent, src_path.stem, lines, man,
                  issues, summary, src_path.name, src_path, model=model_tag())
    return {"file": str(src_path), "issues": issues, **summary,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "elapsed_s": round(elapsed, 1),
            "src_bytes": src_path.stat().st_size, "src_lines": len(lines)}


def derive_run_paths(out=None, batch=False):
    """(log_path, result_path)：账目/日志路径选择（BUG-21 可单测）。

    规则：--out 只隔离产物不隔离账目 = 定时炸弹（R27 冒烟实际覆盖过 pilot 账目，
    靠 git 恢复）。凡 --out 独立输出，log/result 一律跟随输出目录名派生，
    绝不写默认账目；默认账目只在不带 --out 的正式跑（pilot/batch-C）时写。
    """
    if out:
        tag = Path(out).name
        log_dir = Path(os.environ.get("RESLICE_LOG_DIR", str(ROOT / "logs")))
        data_dir = Path(os.environ.get("RESLICE_DATA_DIR", str(ROOT / "data")))
        log_dir.mkdir(parents=True, exist_ok=True)
        data_dir.mkdir(parents=True, exist_ok=True)
        return (log_dir / f"reslice_{tag}_log.txt",
                data_dir / f"reslice_{tag}_result.json")
    if batch:
        return (ROOT / "logs/reslice_batch_c_log.txt",
                ROOT / "data/reslice_batch_c_result.json")
    return (ROOT / "logs/reslice_pilot_log.txt",
            ROOT / "data/reslice_pilot_result.json")


def derive_summary_path(out=None):
    """batch 汇总路径(BUG-28 可单测):与 derive_run_paths 同则派生。

    BUG-28(Gate 首攻面发现):batch summary 此前硬编码写
    `data/reslice_batch_c_summary.json`——任何带 --out 的独立批量跑
    (如 PAC 对抗语料)都会静默冲掉生产 batch-C 的证据工件,
    属 C-01 家族(过期/被覆盖的证据工件)。--out 时一律按输出目录名派生。
    """
    if out:
        return ROOT / f"data/reslice_{Path(out).name}_summary.json"
    return ROOT / "data/reslice_batch_c_summary.json"


def recompile_outputs(out_root):
    """从已有 manifest 重编译切片/锚点产出(不调 LLM),返回份数。

    BUG-26(R41 readiness gate 发现):必须把完整 manifest(含
    identity_version/sections)传给 write_outputs——早期实现只传
    {"units": ...},write_outputs 的身份头拷贝(k in man)恒不触发,
    重编译会静默洗掉 v2 身份头,使 QC 降级走 v1 存量语义、违反
    "resolver 只消费 v2" 的契约。单元级身份字段(section_ref 等)虽在
    units 内,单独存在不足以支撑 v2 判定。
    """
    n = 0
    n_blocked = 0
    for mf in sorted(out_root.rglob("*.manifest.json")):
        man_full = json.loads(mf.read_text(encoding="utf-8"))
        src = Path(man_full["source_file"])
        # P2-FIX: manifest.source_file 可能是相对路径（如 Ocr-markdown\会考\物理\x.md）。
        # 统一规范化为绝对路径，后续 read_text 与 write_outputs 的 rel_out 都用同一个 src。
        if not src.is_absolute():
            src = ROOT / src
        if not src.is_file():
            raise FileNotFoundError(
                f"recompile source not found: {src} (from {mf.name})"
            )
        text = re.sub(r"<!--\s*META:[^>]*-->\n?", "",
                      src.read_text(encoding="utf-8", errors="replace"))
        lines = text.splitlines()
        # T17: upgrade legacy manifests through the same Producer fallback
        # (no LLM). Keeps originals on disk until write_outputs overwrites
        # THIS run's out_root copy only.
        # Option spans (same fallbacks as process_file): image-letter (PHY Q16),
        # orphan table (BIO Q30), and phantom-label prune (CHEM Q2/Q17/Q20).
        _expand_option_spans(man_full, lines)
        _expand_composite_option_spans(man_full, lines)
        _expand_image_letter_option_spans(man_full, lines)
        _expand_orphan_table_into_stem(man_full, lines)
        _normalize_inline_answer_evidence(man_full, lines)
        _normalize_answer_table_evidence(man_full, lines)
        # T20-BF: completeness declaration on recompile path too.
        _assign_answer_completeness(man_full, lines)
        meta = man_full.get("annotation_meta", {})
        # G2-A 方案 A：recompile 旁路同样过门禁（DSH 预检）。json_evidence
        # 缺失/JSONL 缺失 → verdict=FAIL 落盘：recompile 产物不得进 G2-B。
        _jl = src.parent / f"{src.stem}.ocr_raw.jsonl"
        _ev = None
        _layout = None
        if _jl.is_file():
            try:
                _ev = json_evidence_map.build_line_evidence(text, _jl)
            except Exception:
                _ev = None
            try:
                _layout = ocr_layout.build_layout_evidence(text, _jl)
            except Exception:
                _layout = None
        _gate = json_struct_verify.run_generation_gate(
            man=man_full, ev_map=_ev, md_text=text, jsonl_path=_jl,
            recorded=meta.get("json_evidence"),
            prompt_sha256=(meta.get("json_evidence") or {}).get("prompt_sha256"),
            mode="recompile")
        man_full.setdefault("annotation_meta", {})
        if _layout is not None:
            man_full["annotation_meta"]["image_layout"] = {
                "digest": ocr_layout.layout_digest(_layout),
                "summary": _layout["summary"],
                "risks": _layout["risks"],
                "placements": _layout["placements"],
                "multi_image_groups": _layout["multi_image_groups"],
            }
        # E-1：recompile 同一门禁——FAIL 不写出可用 Manifest（write_outputs 不调用），
        # 陈旧 manifest 改名隔离 + 失败标记落盘。
        if _gate["verdict"] == "FAIL":
            man_full["annotation_meta"]["json_struct_verification"] = _gate
            _diag = _record_gate_failure(mf.parent, src, _gate)
            _quarantine_stale_manifest(mf.parent, mf.stem.replace(".manifest", ""))
            n_blocked += 1
            print(f"[recompile][GATE-FAIL] {mf.name} —— 正式产物未写出，诊断 {_diag.name}")
            continue
        man_full["annotation_meta"]["json_struct_verification"] = _gate
        write_outputs(mf.parent, mf.stem.replace(".manifest", ""), lines,
                      man_full,
                      meta.get("validation_issues", []),
                      {"warnings": meta.get("warnings", [])}, src.name, src,
                      model=man_full.get("model", DEFAULT_MODEL))
        n += 1
        print(f"[recompile] {mf.stem.replace('.manifest', '')}")
    if n_blocked:
        print(f"[recompile] 门禁阻断 {n_blocked} 份（不得进 G2-B）")
    return n


def main():
    global OUT_ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--file")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--resume", action="store_true",
                    help="跳过 manifest 已存在的输出（断点续跑）")
    ap.add_argument("--recompile", action="store_true",
                    help="从已有 manifest 重编译切片/锚点产出（不调 LLM）")
    ap.add_argument("--batch",
                    help="批量清单 JSON（[{file,tier},...]），走独立输出/日志/结果")
    ap.add_argument("--out",
                    help="输出目录（默认随 pilot/batch；--out 可覆盖）")
    ap.add_argument("--workers", type=int, default=1,
                    help="并发执行的线程数（batch 模式用；默认 1=串行）")
    args = ap.parse_args()

    if args.recompile:
        n = recompile_outputs(OUT_ROOT)
        print(f"===== recompile 完成：{n} 份 =====")
        return

    tier_of = {}
    if args.batch:
        picks = json.loads(Path(args.batch).read_text(encoding="utf-8"))
        files = [Path(p["file"]) for p in picks]
        tier_of = {p["file"]: p.get("tier") for p in picks}
    elif args.pilot:
        picks = json.loads((ROOT / "data/reslice_pilot_files.json").read_text(encoding="utf-8"))
        # 试点优先：先跑失败代价小的
        files = [Path(p["file"]) for p in picks]
        # 重切源应为原始 md（非 v6）：同名文件在 Ocr-markdown\{grade}\{subject}\ 下
        resolved = []
        for f in files:
            rel = f.relative_to(SRC_ROOT / "auto-annotated-v6")
            cand = SRC_ROOT / rel
            resolved.append(cand if cand.exists() else f)
        files = resolved
    else:
        files = [Path(args.file)]
    if args.limit:
        files = files[: args.limit]

    # 输出目录：批量默认独立，不碰 pilot；--out 可覆盖
    if args.out:
        OUT_ROOT = Path(args.out)
    elif args.batch:
        OUT_ROOT = SRC_ROOT / "reslice-batch-C"

    # 并发守卫：同一规范化输出目录仅允许一个活跃 reslice 进程。
    # 规则：lock 文件记录 PID；PID 仍在运行 → 拒绝；PID 已死 → 清理旧锁后继续。
    import json as _json_for_lock
    _tag_for_lock = Path(args.out).name if args.out else (args.batch and "batch-C" or "pilot")
    _lock_dir = Path(os.environ.get("RESLICE_LOCK_DIR", str(ROOT / "data")))
    _lock_dir.mkdir(parents=True, exist_ok=True)
    _lock_path = _lock_dir / f"reslice_{_tag_for_lock}.lock"
    _lock_path.parent.mkdir(parents=True, exist_ok=True)
    if _lock_path.exists():
        try:
            _lock_data = _json_for_lock.loads(_lock_path.read_text(encoding="utf-8-sig"))
            _old_pid = _lock_data.get("pid")
            _old_out = _lock_data.get("out", "")
            if _old_pid:
                try:
                    import ctypes
                    _kernel32 = ctypes.windll.kernel32
                    _h = _kernel32.OpenProcess(0x1000, False, int(_old_pid))  # PROCESS_QUERY_LIMITED_INFORMATION
                    if _h:
                        _kernel32.CloseHandle(_h)
                        sys.exit(
                            f"CONCURRENT RESLICE DETECTED (PID {_old_pid} still alive).\n"
                            f"  lock: {_lock_path}\n"
                            f"  out:  {_old_out}\n"
                            f"  Aborting to prevent concurrent writes to the same output directory."
                        )
                except (ValueError, OSError):
                    pass  # PID invalid or process gone
            # PID dead → stale lock, clean up
            _lock_path.unlink(missing_ok=True)
        except Exception:
            _lock_path.unlink(missing_ok=True)  # corrupt lock → clean up
    # Acquire lock (PID + output dir for diagnostics)
    _lock_path.write_text(
        _json_for_lock.dumps({"pid": os.getpid(), "out": str(OUT_ROOT), "ts": time.time()}),
        encoding="utf-8",
    )
    import atexit as _atexit_for_lock
    _atexit_for_lock.register(lambda: _lock_path.unlink(missing_ok=True))

    # 账目/日志：--out 一律派生隔离（BUG-21），默认账目只在正式跑时写
    log_path, result_path = derive_run_paths(args.out, bool(args.batch))
    # fresh checkout 没有 logs/、data/（含 CI 环境）：目录兜底，避免 open() 崩
    log_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.parent.mkdir(parents=True, exist_ok=True)

    import threading
    log_lock = threading.Lock()

    def log(msg):
        with log_lock:
            print(msg, flush=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(msg + "\n")

    results = []
    prev = {}
    if args.resume and result_path.exists():
        try:
            for r in json.loads(result_path.read_text(encoding="utf-8")):
                prev[r.get("file", "")] = r
        except Exception:
            pass

    # 断点续跑分流：已有 manifest 的跳过，其余进入 todo
    todo = []
    for i, f in enumerate(files):
        rel = rel_out(f, SRC_ROOT)
        manifest_path = OUT_ROOT / rel.parent / f"{f.stem}.manifest.json"
        # E-1 残留防线：resume 三条件（存在且可解析 + 门禁 PASS + 源哈希一致）
        # 才跳过；旧/半截/门禁未过产物一律重跑，不被误当本轮成功。
        _can_skip, _skip_reason = (False, "resume not requested")
        if args.resume:
            _can_skip, _skip_reason = _resume_can_skip(manifest_path, f)
        if args.resume and _can_skip:
            log(f"===== [{i+1}/{len(files)}] {f.name} —— 已有合格输出（门禁 PASS+哈希一致），跳过 =====")
            results.append(prev.get(str(f), {"file": str(f), "skipped": True}))
        elif args.resume and manifest_path.exists():
            log(f"===== [{i+1}/{len(files)}] {f.name} —— 存在旧 manifest 但不合格（{_skip_reason}），重跑 =====")
            todo.append((i, f))
        else:
            todo.append((i, f))

    def run_one(i, f):
        log(f"===== [{i+1}/{len(files)}] {f.name} =====")
        try:
            return process_file(f, log)
        except GenerationGateError as e:
            log(f"[GATE-FAIL] {f.name}: {e}")
            return {"file": str(f), "error": str(e), "gate_failed": True}
        except Exception as e:
            log(f"[FAIL] {f.name}: {type(e).__name__} {e}")
            return {"file": str(f), "error": str(e)}

    def flush_results():
        # 增量落盘：中断也不丢已完成结果
        result_path.write_text(
            json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8",
            newline="")  # BUG-16:禁 Windows CRLF 翻转

    if args.workers > 1 and len(todo) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        log(f"===== 并发模式：workers={args.workers}，待处理 {len(todo)} 份 =====")
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(run_one, i, f): f for i, f in todo}
            for fut in as_completed(futs):
                results.append(fut.result())
                flush_results()
    else:
        for i, f in todo:
            results.append(run_one(i, f))
            flush_results()

    flush_results()
    ok = sum(1 for r in results if not r.get("error") and not r.get("issues"))
    log(f"===== 完成：{ok}/{len(results)} 无校验问题 =====")

    if args.batch:
        from collections import Counter
        done = [r for r in results if not r.get("error") and not r.get("skipped")]
        tot_p = sum(r.get("prompt_tokens") or 0 for r in done)
        tot_c = sum(r.get("completion_tokens") or 0 for r in done)
        tot_t = sum(r.get("elapsed_s") or 0 for r in done)
        by_tier = {}
        for r in done:
            tr = tier_of.get(r.get("file"), "?") or "?"
            b = by_tier.setdefault(tr, {"n": 0, "bytes": 0, "llm_s": 0,
                                        "prompt_tokens": 0, "completion_tokens": 0})
            b["n"] += 1
            b["bytes"] += r.get("src_bytes") or 0
            b["llm_s"] += r.get("elapsed_s") or 0
            b["prompt_tokens"] += r.get("prompt_tokens") or 0
            b["completion_tokens"] += r.get("completion_tokens") or 0
        summary = {
            "when": time.strftime("%Y-%m-%d %H:%M"),
            "n_files": len(results),
            "n_ok": ok,
            "n_error": sum(1 for r in results if r.get("error")),
            "n_gate_failed": sum(1 for r in results if r.get("gate_failed")),
            "gate_failed_files": [r.get("file") for r in results if r.get("gate_failed")],
            "g2b_input_excluded": [r.get("file") for r in results
                                   if r.get("error") or r.get("skipped")],
            "n_no_issues": ok,
            "total_src_bytes": sum(r.get("src_bytes") or 0 for r in done),
            "total_prompt_tokens": tot_p,
            "total_completion_tokens": tot_c,
            "total_llm_seconds": round(tot_t),
            "avg_llm_seconds_per_file": round(tot_t / max(len(done), 1), 1),
            "tokens_per_1k_chars": round((tot_p + tot_c) /
                                         max(1, sum(r.get("src_bytes") or 0 for r in done) / 1000 * 1), 2),
            "by_tier": by_tier,
            "files": [{"file": r.get("file"), "tier": tier_of.get(r.get("file")),
                       "elapsed_s": r.get("elapsed_s"),
                       "prompt_tokens": r.get("prompt_tokens"),
                       "completion_tokens": r.get("completion_tokens"),
                       "units": r.get("units"),
                       "n_issues": len(r.get("issues") or [])} for r in results],
        }
        derive_summary_path(args.out).write_text(
            json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8",
            newline="")  # BUG-16:禁 Windows CRLF 翻转
        log(f"[汇总] 成功 {len(done)}/{len(results)} | prompt {tot_p:,} + completion "
            f"{tot_c:,} tokens | LLM 合计 {round(tot_t)}s | 均 {summary['avg_llm_seconds_per_file']}s/份")


if __name__ == "__main__":
    main()
