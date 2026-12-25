# -*- coding: utf-8 -*-
"""Question segmentation for the canonical line plane.

Deterministic, rule-based: section headers, printed question numbers, option
blocks, answer sections (inline / block / compact list / table) and
explanation blocks.

The output is a *declaration* (not a correction) of what the source lines
contain; unparseable structure is reported as a flag, never guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import composite as composite_mod

CN_NUM = "一二三四五六七八九十"
SECTION_RE = re.compile(rf"^\s*([{CN_NUM}]+)\s*[、.．]\s*(.*)$")
PART_RE = re.compile(r"^\s*第\s*[一二三四五六七八九十ⅠⅡⅢIV]+\s*(?:部分|卷|节)")
INSTRUCTION_RE = re.compile(
    r"^(答题前|本次练习|请|考生|考试|本试卷|答卷|注意事项|提示|说明|班级|姓名|考号)"
)
INSTRUCTION_HEAD_RE = re.compile(r"^\s*(?:注意|注意事项|要求|答题要求|说明|考生须知)\s*[:：]?\s*$")
MATERIAL_ADMIN_RE = re.compile(
    r"注意事项|答题卡|2B铅笔|黑色签字笔|准考证|考试时间|本试卷"
)
MATERIAL_ADMIN_ANCHOR_RE = re.compile(
    r"注意事项|本试卷|准考证|2B铅笔|黑色签字笔"
)
MATERIAL_ADMIN_WEAK_RE = re.compile(r"答题卡|考试时间")
MATERIAL_ADMIN_GENERIC_RE = re.compile(r"填写|学号|姓名|班级|考号")
MATERIAL_ADMIN_INSTRUCTION_RE = re.compile(
    r"^\s*(?:从每题|从下列|"
    r"阅读(?:以下|下列|下面)(?:的)?(?:材料|短文|文字|内容)|"
    r"根据(?:短文|材料|下列)|选出)"
)
QNUM_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]\s*(?=\D|$)")
SUBNUM_RE = re.compile(r"^\s*(?:[（(]\s*(\d{1,2})\s*[)）]|([①-⑳]))\s*")
OPT_RE = re.compile(r"(?:(?<=^)|(?<=[\s\t]))([A-H])\s*[.．、]\s*")
OPT_LINE_RE = re.compile(r"^\s*([A-H])\s*[.．、:：]\s*")
ANSWER_SECTION_RE = re.compile(
    r"^\s*(?:参考答案(?:与解析|及解析)?|答案与解析|答案及解析|"
    r"参考答案与试题解析|答案)\s*$"
)
ANSWER_MARK_RE = re.compile(r"【\s*(答案|解析|详解|分析|点睛|考点|解答)\s*】")
BLANK_RE = re.compile(r"_{3,}|（\s*）|\(\s*\)|＿{2,}")
ESSAY_RE = re.compile(r"(作文|写作|书面表达|读后续写|应用文写作)")
INLINE_LIST_RE = re.compile(r"(\d{1,3})\s*[.．、]\s*([A-H]{1,4})")
RANGE_LIST_RE = re.compile(r"(\d{1,2})\s*[-–—~至]\s*(\d{1,2})\s*[:：]?\s*([A-H]{2,20})")
PLAIN_LIST_RE = re.compile(r"^\s*(\d{1,3})\s*[.．、]\s*(.+)$")


@dataclass
class Opt:
    label: str
    text: str
    line_start: int
    line_end: int


@dataclass
class Q:
    number: int
    section: str = ""
    section_ordinal: int = 1
    stem_start: int = 0
    stem_end: int = 0
    stem_text: str = ""
    material_lines: tuple[int, int] | None = None
    material_text: str = ""
    options: list[Opt] = field(default_factory=list)
    option_start: int = 0
    option_end: int = 0
    answer: str = ""
    answer_lines: tuple[int, int] | None = None
    answer_kind: str = ""          # inline | block | compact | table | none
    explanation: str = ""
    explanation_lines: tuple[int, int] | None = None
    qtype: str = "short_answer"
    flags: list[str] = field(default_factory=list)
    ready: bool = False


def _clean(s: str) -> str:
    return re.sub(r"[\t\u3000]+", " ", s or "").strip()


def _short(line: str, n: int = 40) -> str:
    return line[:n]


def _is_admin_anchor_line(text: str) -> bool:
    """Return whether a line provides explicit exam-administration context."""
    t = (text or "").strip()
    if not t:
        return False
    if len(t) > 100 or not MATERIAL_ADMIN_ANCHOR_RE.search(t):
        return False
    # A leading anchor must read like a heading/instruction, not like a
    # sentence that merely mentions the same word.
    if t.endswith(("。", "！", "？")) or "，" in t or "," in t:
        return False
    return True


def _is_admin_leading_line(text: str) -> bool:
    """True for an admin startup line, including weak-only preludes."""
    t = (text or "").strip()
    if not t:
        return False
    if _is_admin_anchor_line(t):
        return True
    # A real exam preamble often starts with a full sentence such as
    # "本试卷分为..." or "考生须..." without a separate heading.
    if len(t) <= 200 and re.match(
        r"^(?:本试卷|考生须|考生应|注意事项|准考证号)", t
    ):
        return True
    if "考试时间" in t and re.search(r"\d+\s*分钟", t):
        return True
    if "答题卡" in t and re.match(
        r"^(?:\d+\s*[.．、]\s*)?(?:请|用|把|将|在|答题卡|考生|注意)", t
    ):
        return True
    if MATERIAL_ADMIN_INSTRUCTION_RE.match(t) and len(t) < 160:
        return True
    if MATERIAL_ADMIN_GENERIC_RE.search(t) and len(t) <= 100:
        if re.match(r"^(?:请|认真|用|在|把|将|姓名|学号|班级|考号)", t):
            return True
    return False


def _looks_like_passage(text: str) -> bool:
    t = (text or "").strip()
    return bool(
        len(t) > 100 or t.endswith(("。", "！", "？")) or "，" in t or "," in t
    )


def _is_admin_prefix_line(text: str) -> bool:
    """Classify a line only while consuming a leading admin/title block.

    This is deliberately not a global passage filter.  Passage lines that
    merely mention a class, a person or a dialogue are kept once the leading
    prefix ends.
    """
    t = (text or "").strip()
    if not t:
        return False
    if MATERIAL_ADMIN_ANCHOR_RE.search(t) and len(t) <= 120:
        # A passage line that starts with or mentions 准考证/注意事项 is not
        # consumed merely because the admin block was already open.
        if (
            ("准考证" in t or "注意事项" in t)
            and (t.endswith(("。", "！", "？")) or "，" in t or "," in t)
        ):
            pass
        else:
            return True
    # Weak admin terms are admin only in an explicit instruction shape; a
    # passage may legitimately say "考试时间安排表..." or mention 答题卡.
    if MATERIAL_ADMIN_WEAK_RE.search(t) and len(t) <= 120:
        if "考试时间" in t and re.search(r"\d+\s*分钟", t):
            return True
        if "答题卡" in t and re.match(
            r"^(?:\d+\s*[.．、]\s*)?(?:请|用|把|将|在|答题卡|考生|注意)",
            t,
        ):
            return True
    if INSTRUCTION_HEAD_RE.match(t) or PART_RE.match(t):
        return True
    if SECTION_RE.match(t) and len(t) < 100:
        return True
    if MATERIAL_ADMIN_INSTRUCTION_RE.match(t) and len(t) < 160:
        return True
    if MATERIAL_ADMIN_GENERIC_RE.search(t) and len(t) <= 100:
        if re.match(r"^(?:请|认真|用|在|把|将|姓名|学号|班级|考号)", t):
            return True
    numbered = QNUM_RE.match(t)
    if numbered:
        rest = t[numbered.end():].strip()
        if (
            MATERIAL_ADMIN_GENERIC_RE.search(rest)
            and re.match(r"^(?:请|认真|用|在|把|将|姓名|学号|班级|考号)", rest)
            and len(t) <= 100
        ):
            return True
    return False


class Segmenter:
    def __init__(self, lines: list[Any], subject: str = "", context: dict | None = None):
        self.lines = lines
        self.text = [getattr(x, "text", "") if not isinstance(x, dict) else x["text"] for x in lines]
        self.n = len(self.text)
        self.subject = subject
        self.context = context or {}
        self.flags: list[str] = []

    # ---------- phase helpers ----------
    def _answer_section_start(self) -> int | None:
        qn_seen = 0
        best = None
        for i, t in enumerate(self.text):
            if QNUM_RE.match(t):
                qn_seen += 1
            if qn_seen >= 3 and ANSWER_SECTION_RE.match(t):
                # require at least 3 following numbered answer lines
                tail = self.text[i + 1:i + 30]
                hits = sum(1 for x in tail if QNUM_RE.match(x) or ANSWER_MARK_RE.search(x))
                if hits >= 2:
                    best = i
                    break
        return best

    def _question_starts(self, end: int) -> list[int]:
        # Question numbering never starts before the first real section header
        # (preface items "1.答题前..." are instructions, not questions).
        first_section = 0
        for i in range(end):
            if PART_RE.match(self.text[i]) or (
                SECTION_RE.match(self.text[i])
            ):
                first_section = i
                break
        cands: list[tuple[int, int]] = []
        in_instruction_block = False
        for i in range(first_section, end):
            if INSTRUCTION_HEAD_RE.match(self.text[i]):
                in_instruction_block = True
                continue
            if PART_RE.match(self.text[i]) or (
                SECTION_RE.match(self.text[i]) and len(self.text[i]) < 200
            ):
                in_instruction_block = False
            m = QNUM_RE.match(self.text[i])
            if not m:
                continue
            if in_instruction_block:
                # ``注意：1.词数... 2.开头...`` are writing instructions, not
                # two standalone questions (nor a shared-material composite).
                continue
            num = int(m.group(1))
            if num > 80:
                continue
            rest = self.text[i][m.end():].strip()
            if not rest or rest[0] in "分页" or re.match(r"^\d", rest):
                continue
            if INSTRUCTION_RE.match(rest):
                continue
            cands.append((i, num))
        # keep a monotone chain (allow restart at section boundaries)
        chosen: list[int] = []
        expected = 1
        last_num = 0
        for i, num in cands:
            if not chosen:
                if num <= 3:
                    chosen.append(i)
                    expected = num + 1
                    last_num = num
                continue
            if num == expected or (num > expected and num <= expected + 2) or num == last_num + 1:
                chosen.append(i)
                expected = num + 1
                last_num = num
            elif num == 1 and self._is_section_boundary(chosen[-1], i):
                chosen.append(i)
                expected = 2
                last_num = 1
        return chosen

    def _is_section_boundary(self, a: int, b: int) -> bool:
        for j in range(a + 1, b):
            t = self.text[j]
            if PART_RE.match(t) or (SECTION_RE.match(t) and len(t) < 200):
                return True
        return False

    def _section_of(self, idx: int) -> tuple[str, int]:
        label = ""
        ordinal = 1
        for j in range(idx, -1, -1):
            t = self.text[j]
            m = SECTION_RE.match(t) or PART_RE.match(t)
            if m and len(t) < 200:
                label = t.strip()
                break
        # ordinal: count same-label sections before this question
        for k in range(0, idx):
            if self.text[k].strip() == label and label:
                ordinal += 1
        return label, ordinal

    # ---------- options ----------
    def _parse_options(self, start: int, end: int) -> tuple[list[Opt], int, int, int]:
        """Return (options, first_opt_line_idx, last_opt_line_idx, stem_end_idx)."""
        first = None
        for i in range(start, end):
            if OPT_LINE_RE.match(self.text[i]) or OPT_RE.search(self.text[i]):
                first = i
                break
        if first is None:
            return [], start, start, end

        opts: list[Opt] = []
        i = first
        while i < end:
            t = self.text[i]
            m = OPT_LINE_RE.match(t)
            if m:
                label = m.group(1)
                text = t[m.end():].strip()
                # split further inline options on the same line
                parts = re.split(r"(?=(?:^|\s)[A-H]\s*[.．、]\s*)", text)
                parts = [p for p in parts if p.strip()]
                if len(parts) > 1:
                    # first part belongs to the current label (label stripped)
                    opts.append(Opt(label, parts[0].strip(), i + 1, i + 1))
                    for p in parts[1:]:
                        mm = re.match(r"\s*([A-H])\s*[.．、]\s*", p)
                        if mm:
                            opts.append(Opt(mm.group(1), p[mm.end():].strip(), i + 1, i + 1))
                else:
                    opts.append(Opt(label, text, i + 1, i + 1))
                i += 1
                continue
            # inline options inside a stem line (A．... B．... C．... D．...)
            marks = list(OPT_RE.finditer(t))
            if len(marks) >= 2:
                for k, mm in enumerate(marks):
                    s = mm.end()
                    e = marks[k + 1].start() if k + 1 < len(marks) else len(t)
                    opts.append(Opt(mm.group(1), t[s:e].strip(), i + 1, i + 1))
                i += 1
                continue
            break

        # validate labels: exactly A.. consecutive from A, >= 3
        labels = [o.label for o in opts]
        valid = bool(labels) and labels[0] == "A" and len(labels) >= 3 and all(
            labels[k] == chr(ord("A") + k) for k in range(len(labels))
        )
        if not valid:
            return [], start, start, end
        last = opts[-1].line_end - 1
        return opts, first, last, first

    # ---------- answers ----------
    def _parse_answer_block(self, start: int, end: int) -> tuple[dict[int, dict], list[str]]:
        """Parse an answer section into {number: {answer, lines, explanation, expl_lines}}.

        Two real teacher-version layouts are supported:

        * ``N. 【答案】B`` … (declared answer marker)
        * ``N. 【分析】…【解答】… 故选：C。`` (answer embedded in the prose;
          common in chemistry/physics teacher editions)

        and the ``N.`` re-stated-stem layout where ``【答案】`` appears after a
        repeated question block.
        """
        out: dict[int, dict] = {}
        warns: list[str] = []
        blocks: list[dict] = []
        cur = None
        for i in range(start, end):
            t = self.text[i]
            m = QNUM_RE.match(t)
            if m and 1 <= int(m.group(1)) <= 80:
                cur = {"num": int(m.group(1)), "start": i + 1, "end": i + 1}
                blocks.append(cur)
                i += 1
                continue
            if cur is not None and t.strip():
                cur["end"] = i + 1
            i += 1
        for b in blocks:
            lines = self.text[b["start"] - 1:b["end"]]
            text = "\n".join(lines)
            ans = ""
            mm = re.search(r"【\s*答案\s*】\s*([^\n【]*)", text)
            if mm:
                ans = mm.group(1).strip()
            else:
                mm = re.search(
                    r"(?:故选|故答案为|答案为|答案)\s*[:：为是]?\s*([A-H]{1,4})(?![A-Za-z])",
                    text,
                )
                if mm:
                    ans = mm.group(1)
            if not ans:
                mm = re.search(r"^\s*\d{1,3}\s*[.．、]\s*([A-H]{1,4})\s*(?:$|[^\w])", text)
                if mm:
                    ans = mm.group(1)
            # explanation: from the first explanation marker onward
            em = re.search(r"【\s*(?:解析|详解|分析|点睛|考点|解答)\s*】", text)
            explanation = ""
            expl_lines = None
            if em:
                explanation = text[em.start():]
                explanation = re.sub(r"【\s*(?:解析|详解|分析|点睛|考点|解答)\s*】", "", explanation).strip()
                pre = text[:em.start()]
                expl_lines = [b["start"] + pre.count("\n"), b["end"]]
            if not ans:
                warns.append(f"answer_empty:{b['num']}")
            out[b["num"]] = {
                "answer": ans,
                "lines": [b["start"], b["end"]],
                "explanation": explanation,
                "expl_lines": expl_lines,
            }
        return out, warns

    def _parse_compact(self, start: int, end: int) -> dict[int, str]:
        blob = " ".join(self.text[start:end])
        blob = ANSWER_MARK_RE.sub(" ", blob)
        out: dict[int, str] = {}
        for m in INLINE_LIST_RE.finditer(blob):
            num, letter = int(m.group(1)), m.group(2)
            if 1 <= num <= 80:
                out[num] = letter
        return out

    def _parse_answer_table(self, start: int, end: int) -> dict[int, str]:
        out: dict[int, str] = {}
        for i in range(start, end - 1):
            nums = re.findall(r"\b(\d{1,2})\b", self.text[i])
            nxt = self.text[i + 1]
            letters = re.findall(r"(?<![A-Za-z])([A-H])(?![A-Za-z])", nxt)
            if len(nums) >= 3 and len(letters) >= 3 and len(nums) == len(letters):
                for n, l in zip(nums, letters):
                    out[int(n)] = l
        return out

    def _parse_range_compact(self, start: int, end: int) -> dict[int, str]:
        out: dict[int, str] = {}
        for i in range(start, end):
            for m in RANGE_LIST_RE.finditer(self.text[i]):
                a, b, letters = int(m.group(1)), int(m.group(2)), m.group(3)
                if 1 <= a <= 80 and a <= b <= a + 30 and len(letters) == b - a + 1:
                    for k, ch in enumerate(letters):
                        out[a + k] = ch
        return out

    def _parse_plain_list(self, start: int, end: int) -> dict[int, dict]:
        """Plain ``N. value`` answer lists (English fill / short answers)."""
        out: dict[int, dict] = {}
        cur = None
        for i in range(start, end):
            t = self.text[i]
            if not t.strip():
                continue
            if INSTRUCTION_RE.match(t) or PART_RE.match(t):
                continue
            m = PLAIN_LIST_RE.match(t)
            if m:
                num = int(m.group(1))
                if not (1 <= num <= 80):
                    continue
                if num not in out:
                    out[num] = {"answer": m.group(2).strip(),
                                "lines": [i + 1, i + 1],
                                "explanation": "", "expl_lines": None}
                    cur = num
                    continue
            if cur is not None:
                rec = out[cur]
                rec["answer"] = (rec["answer"] + " " + t.strip()).strip()
                rec["lines"][1] = i + 1
        return out

    # ---------- main ----------
    def run(self) -> dict[str, Any]:
        ans_start = self._answer_section_start()
        q_end = ans_start if ans_start is not None else self.n
        starts = self._question_starts(q_end)
        if not starts:
            return {
                "questions": [], "units": [], "composite_units": [],
                "answer_section": None,
                "flags": ["no_question_numbering"],
                "stats": {"lines": self.n, "questions": 0, "with_answer": 0,
                          "with_options": 0, "ready": 0},
            }

        end_answers: dict[int, dict] = {}
        answer_format = None
        if ans_start is not None:
            marker, _ = self._parse_answer_block(ans_start + 1, self.n)
            range_ans = self._parse_range_compact(ans_start + 1, self.n)
            compact = self._parse_compact(ans_start + 1, self.n)
            table = self._parse_answer_table(ans_start + 1, self.n)
            plain = self._parse_plain_list(ans_start + 1, self.n)
            for src, fmt in (
                (marker, "block"), (range_ans, "range"), (compact, "compact"),
                (table, "table"), (plain, "plain"),
            ):
                for num, rec in src.items():
                    if num not in end_answers:
                        if isinstance(rec, str):
                            end_answers[num] = {
                                "answer": rec, "lines": [ans_start + 1, ans_start + 1],
                                "explanation": "", "expl_lines": None, "format": fmt,
                            }
                        else:
                            rec.setdefault("format", fmt)
                            end_answers[num] = rec
            answer_format = "mixed"

        questions: list[Q] = []
        current_material: tuple[int, int] | None = None
        current_material_text = ""
        prev_end = 0
        prev_section = ""
        for qi, si in enumerate(starts):
            end = starts[qi + 1] if qi + 1 < len(starts) else q_end
            m = QNUM_RE.match(self.text[si])
            num = int(m.group(1))
            section, ordinal = self._section_of(si)
            if section != prev_section:
                current_material = None
                current_material_text = ""
                prev_section = section
            q = Q(number=num, section=section, section_ordinal=ordinal)

            # prelude material: non-question lines between prev question end and this start
            pre = [j for j in range(prev_end, si) if self.text[j].strip()]
            if len(pre) >= 2:
                # Exam-administration prelude must not become shared material,
                # but a real passage following that prelude must remain material.
                # Drop the leading title/admin block and stop at the first
                # genuine passage line; never drop the whole passage merely
                # because an admin marker appeared earlier.
                material_pre = pre
                # Only a leading admin block may be stripped. An anchor word
                # later inside a genuine passage must not start a global cut.
                admin_start = None
                for k, j in enumerate(pre):
                    text = self.text[j].strip()
                    if _is_admin_leading_line(text):
                        prior = [self.text[pre[m]].strip() for m in range(k)]
                        if all(
                            len(x) <= 60
                            and not _looks_like_passage(x)
                            for x in prior
                        ):
                            admin_start = k
                        break
                    if _looks_like_passage(text):
                        break
                if admin_start is not None:
                    start = admin_start
                    material_pre = []
                    k = start
                    while k < len(pre):
                        if _is_admin_prefix_line(self.text[pre[k]]):
                            k += 1
                            continue
                        material_pre = pre[k:]
                        break
                joined = "\n".join(self.text[j] for j in material_pre)
                text_only = all(
                    getattr(self.lines[j], "kind", "text") == "text"
                    and not getattr(self.lines[j], "images", None)
                    for j in material_pre
                )
                if (
                    material_pre
                    and len(joined) >= 120
                    and text_only
                    and not ANSWER_SECTION_RE.match(self.text[material_pre[0]])
                ):
                    current_material = (material_pre[0] + 1, material_pre[-1] + 1)
                    current_material_text = joined
                else:
                    current_material = None
                    current_material_text = ""
            if current_material:
                q.material_lines = current_material
                q.material_text = current_material_text

            opts, first_opt, last_opt, stem_end = self._parse_options(si, end)
            q.stem_start = si + 1
            q.stem_end = stem_end if opts else end
            q.options = opts
            q.option_start = first_opt + 1 if opts else 0
            q.option_end = last_opt + 1 if opts else 0
            q.stem_text = "\n".join(
                self.text[j] for j in range(si, stem_end) if self.text[j].strip()
            )

            # inline answer within question block
            inline = None
            for j in range(si, end):
                mm = ANSWER_MARK_RE.search(self.text[j])
                if mm and mm.group(1) == "答案":
                    inline = j
                    break
            if inline is not None:
                val = ANSWER_MARK_RE.sub("", self.text[inline]).strip()
                q.answer = val
                q.answer_lines = (inline + 1, inline + 1)
                q.answer_kind = "inline"
                q.stem_end = inline
                q.stem_text = "\n".join(
                    self.text[j] for j in range(si, inline) if self.text[j].strip()
                )
                for j in range(inline + 1, end):
                    t = self.text[j]
                    if ANSWER_MARK_RE.search(t):
                        continue
                    if t.strip():
                        q.explanation = (q.explanation + "\n" + t).strip()
                        if q.explanation_lines is None:
                            q.explanation_lines = [j + 1, j + 1]
                        else:
                            q.explanation_lines[1] = j + 1
            elif num in end_answers:
                rec = end_answers[num]
                q.answer = rec["answer"].strip()
                q.answer_lines = tuple(rec["lines"])
                q.answer_kind = rec.get("format") or answer_format or "block"
                if rec.get("explanation"):
                    q.explanation = rec["explanation"]
                    q.explanation_lines = tuple(rec["expl_lines"]) if rec.get("expl_lines") else None

            # type inference
            letters = re.sub(r"[^A-Ha-h]", "", q.answer).upper()
            if q.options:
                if len(letters) >= 2 and len(set(letters)) >= 2:
                    q.qtype = "multi_choice"
                else:
                    q.qtype = "single_choice"
            elif BLANK_RE.search(q.stem_text):
                q.qtype = "fill_blank"
            elif ESSAY_RE.search(q.stem_text) or ESSAY_RE.search(section or ""):
                q.qtype = "essay"
            else:
                q.qtype = "short_answer"

            # flags
            if not q.answer:
                q.flags.append("missing_answer")
            if q.options and len(q.options) < 4:
                q.flags.append("options_less_than_4")
            if q.options and letters and q.qtype == "single_choice" and len(letters) != 1:
                q.flags.append("answer_not_single")
            if not q.options and q.qtype == "single_choice":
                q.flags.append("choice_without_options")
            if q.options and stem_end <= si:
                q.flags.append("no_stem")
            if any(getattr(x, "images", None) for x in self.lines[si:end]):
                q.flags.append("contains_image")
            if SUBNUM_RE.search(q.stem_text) and len(SUBNUM_RE.findall(q.stem_text)) >= 2:
                q.flags.append("composite")
            q.ready = not q.flags
            questions.append(q)
            prev_end = end

        # numbering gaps
        nums = [q.number for q in questions]
        gaps = []
        for a, b in zip(nums, nums[1:]):
            if b != a + 1 and b > a:
                gaps.append((a, b))
        if gaps:
            self.flags.append("numbering_gap")
        if ans_start is None:
            self.flags.append("no_answer_section")
        if not any(q.answer for q in questions):
            self.flags.append("no_answers")

        qdicts = [
            {**q.__dict__, "options": [o.__dict__ for o in q.options]}
            for q in questions
        ]
        units = composite_mod.build_units(qdicts, self.text)
        return {
            "questions": qdicts,
            "units": units,
            "composite_units": [u for u in units if u.get("unit_type") == "composite_question"],
            "answer_section": {"start": ans_start + 1, "format": answer_format,
                               "count": len(end_answers)} if ans_start is not None else None,
            "flags": self.flags,
            "stats": {
                "lines": self.n,
                "questions": len(questions),
                "with_answer": sum(1 for q in questions if q.answer),
                "with_options": sum(1 for q in questions if q.options),
                "ready": sum(1 for q in questions if q.ready),
            },
        }


def segment(lines, subject: str = "", context: dict | None = None) -> dict[str, Any]:
    return Segmenter(lines, subject, context).run()


if __name__ == "__main__":
    import json
    import sys

    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
    import extract

    data = extract.load(sys.argv[1])
    out = segment(data["lines"], sys.argv[2] if len(sys.argv) > 2 else "")
    print(json.dumps(out["stats"], ensure_ascii=False, indent=2))
    print("flags:", out["flags"])
    for q in out["questions"][:3]:
        print(q["number"], q["qtype"], q["flags"], q["stem_text"][:80].replace("\n", " / "))
