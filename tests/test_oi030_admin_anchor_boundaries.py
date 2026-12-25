# -*- coding: utf-8 -*-
"""OI-030: admin anchors must not consume genuine passage content."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "exam_import"))

import extract  # noqa: E402
import llm_understanding  # noqa: E402
import segment  # noqa: E402


def _lines(texts):
    return [extract.Line(no=i + 1, text=t) for i, t in enumerate(texts)]


def test_passage_containing_admin_words_is_not_an_admin_anchor():
    lines = _lines([
        "考试时间安排表在校园公告栏上公布了，同学们围在公告栏前认真查看。",
        "大家发现不同科目的考试时间并不相同，于是开始制定自己的复习计划。",
        "考试前，同学们还要核对准考证上的姓名和考场，并按要求准备好文具。",
        "班主任提醒大家，合理安排时间比单纯延长学习时间更加重要，"
        "于是大家把每天的学习任务写进了计划本，并约定每天检查完成情况。",
        "1. 同学们在哪里查看考试安排？",
        "A. 公告栏。 B. 图书馆。",
        "2. 同学们考前还要核对什么？",
        "A. 准考证。 B. 作业本。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]
    assert "准考证" in (out["questions"][0].get("material_text") or "")


def test_admin_prelude_then_passage_starting_with_exam_time_is_material():
    lines = _lines([
        "注意事项",
        "1. 本试卷为笔试，考试时间90分钟。",
        "请将答案填写在答题卡上。",
        "一、阅读理解",
        "考试时间安排表在校园公告栏上公布了，同学们围在公告栏前认真查看。",
        "大家发现不同科目的考试时间并不相同，于是开始制定自己的复习计划。",
        "班主任提醒大家，合理安排时间比单纯延长学习时间更加重要，"
        "于是大家把每天的学习任务写进了计划本，并约定每天检查完成情况。",
        "1. 同学们在哪里查看考试安排？",
        "A. 公告栏。 B. 图书馆。",
        "2. 班主任提醒大家注意什么？",
        "A. 合理安排时间。 B. 增加作业。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    unit = out["composite_units"][0]
    assert unit["classification"]["basis"] == ["B"]
    assert unit["material_lines"][0] == 5
    assert "考试时间安排表" in (out["questions"][0].get("material_text") or "")


def test_llm_prompt_contains_full_line_plane_and_both_standards():
    lines = _lines(["第一行", "第二行", "第三行", "第四行"])
    prompt = llm_understanding.build_prompt(
        lines, subject="语文", source_name="sample.docx"
    )
    assert all(f"[L{i:04d}]" in prompt for i in range(1, 5))
    assert "Standard A" in prompt
    assert "Standard B" in prompt


def test_anchor_on_first_passage_line_is_not_an_admin_prelude():
    lines = _lines([
        "准考证不慎丢失，他慌忙赶到考点办公室寻求帮助。",
        "值班老师先让他核对身份信息，然后联系家长送来证明材料。",
        "他意识到保管好证件也是考试准备的一部分，于是把证件放进了透明文件袋，"
        "还在袋子上写下了自己的姓名和班级，提醒自己每次出发前都要检查一遍。",
        "同学们听说这件事后也纷纷检查自己的证件和文具，教室里的气氛渐渐安静下来。",
        "1. 他为什么赶到考点办公室？",
        "A. 准考证丢失。 B. 忘记带笔。",
        "2. 值班老师先让他做什么？",
        "A. 核对身份信息。 B. 购买文具。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]
    assert "准考证" in (out["questions"][0].get("material_text") or "")


def test_weak_admin_prelude_without_strong_anchor_is_not_material():
    lines = _lines([
        "2023北京某中学高一（上）期中英语",
        "英 语",
        "考试时间90分钟。",
        "请将答案填写在答题卡上。",
        "第一部分 知识运用（共两节，31分）",
        "第一节 语音知识（共6小题；每小题1分，共6分）",
        "从每题所给的A、B、C、D四个选项中，选出每句中划线部分发音与其他三个不同的单词。",
        "1. 下列单词划线部分发音与其他三个不同的是",
        "A. cake B. name C. map D. late",
        "2. 下列单词划线部分发音与其他三个不同的是",
        "A. see B. tree C. bed D. meet",
        "3. 下列单词划线部分发音与其他三个不同的是",
        "A. go B. no C. home D. dog",
    ])
    out = segment.segment(lines, "英语")
    assert out["composite_units"] == []
    assert all(not q.get("material_text") for q in out["questions"])


def test_full_sentence_admin_prelude_is_not_material():
    lines = _lines([
        "2023北京某中学高一（上）期中英语",
        "英 语",
        "本试卷分为第I卷和第II卷两部分，满分100分。",
        "考生须将自己的姓名、班级填写在答题卡上，并按要求作答。",
        "第一部分 知识运用（共两节，31分）",
        "第一节 语音知识（共6小题；每小题1分，共6分）",
        "从每题所给的A、B、C、D四个选项中，选出每句中划线部分发音与其他三个不同的单词。",
        "1. 下列单词划线部分发音与其他三个不同的是",
        "A. cake B. name C. map D. late",
        "2. 下列单词划线部分发音与其他三个不同的是",
        "A. see B. tree C. bed D. meet",
        "3. 下列单词划线部分发音与其他三个不同的是",
        "A. go B. no C. home D. dog",
    ])
    out = segment.segment(lines, "英语")
    assert out["composite_units"] == []
    assert all(not q.get("material_text") for q in out["questions"])
