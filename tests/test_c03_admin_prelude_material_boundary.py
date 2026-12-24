# -*- coding: utf-8 -*-
"""C-03 regression: exam administration prelude is not shared reading material.

The 2023 Beijing 50th Middle School English teacher edition starts with the
exam title, 注意事项 and a section instruction.  That prelude was previously
attached as `material_lines` to questions 1-6, which made Standard B group six
independent vocabulary questions into a false Composite Unit.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "exam_import"))

import extract  # noqa: E402
import segment  # noqa: E402


def _lines(texts):
    return [extract.Line(no=i + 1, text=t) for i, t in enumerate(texts)]


def test_admin_prelude_is_not_material_and_does_not_create_composite():
    lines = _lines([
        "2023北京五十中高一（上）期中英语（教师版）",
        "英   语",
        "注意事项",
        "1. 本试卷为笔试，满分100分，考试时间90分钟。",
        "2. 请将姓名和学号填写在答题卡上。",
        "3. 请用2B铅笔把答题卡上对应题目的答案标号涂黑。",
        "第一部分 知识运用（共两节，31分）",
        "第一节 语音知识（共6小题；每小题1分，共6分）",
        "从每题所给的A、B、C、D四个选项中，选出每句中划线部分发音与其他三个不同的单词。",
        "1. A. leaf B. pleasure C. mean D. reach",
        "2. A. class B. rat C. fact D. bag",
        "3. A. math B. with C. month D. birthday",
    ])
    out = segment.segment(lines, "英语")
    assert all(u["unit_type"] == "standalone_question" for u in out["units"])
    assert out["composite_units"] == []
    assert [q["number"] for q in out["questions"]] == [1, 2, 3]


def test_real_shared_prelude_still_forms_standard_b_composite():
    lines = _lines([
        "一、选择题",
        "材料：一段共享材料，多个小问都必须依赖它才能理解。" * 8,
        "1. 第一题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
        "2. 第二题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
    ])
    out = segment.segment(lines, "测试")
    assert len(out["composite_units"]) == 1
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]


def test_admin_prelude_followed_by_real_passage_keeps_standard_b():
    passage = (
        "A new library opened near the school last week. It has a large "
        "reading room, a quiet study area and a small garden. Students can "
        "borrow books for two weeks and join free reading clubs."
    )
    lines = _lines([
        "注意事项",
        "1. 本试卷为笔试，考试时间90分钟。",
        "请将答案填写在答题卡上。",
        "一、阅读理解",
        passage,
        "1. What is the main idea of the passage?",
        "A. A school library. B. A new library.",
        "2. How long can students keep the books?",
        "A. One week. B. Two weeks.",
    ])
    out = segment.segment(lines, "英语")
    assert len(out["composite_units"]) == 1
    unit = out["composite_units"][0]
    assert unit["classification"]["basis"] == ["B"]
    assert unit["material_lines"] == [5, 5]
    first_question = out["questions"][0]
    assert "注意事项" not in (first_question.get("material_text") or "")
    assert "A new library opened" in (first_question.get("material_text") or "")


def test_chinese_passage_mentioning_class_remains_material():
    lines = _lines([
        "我们班级最近开展了一次关于阅读的讨论。",
        "班主任请几位同学分享自己的读书方法，并记录了大家的建议，"
        "还鼓励大家把阅读计划分享给家人。",
        "有的同学喜欢在安静的图书馆里阅读，有的同学则习惯在睡前读几页书。",
        "经过讨论，大家一致认为坚持阅读能够开阔视野，也能让人更加专注。",
        "1. 文章主要讨论了什么？",
        "A. 班级阅读活动。 B. 体育比赛。",
        "2. 同学们分享的主题是什么？",
        "A. 读书方法。 B. 旅行计划。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]
    assert "我们班级最近" in (out["questions"][0].get("material_text") or "")


def test_chinese_passage_with_dialogue_remains_material():
    lines = _lines([
        "请进。老师微笑着说。",
        "小明走进办公室，把作业本放在桌上，向老师说明了今天迟到的情况。",
        "老师听完后没有批评他，而是和他一起制定了新的作息计划。",
        "窗外的阳光照进办公室，小明终于明白了守时的重要性，也决定以后提前出门，"
        "这次谈话让他逐渐改变了原来的习惯。",
        "1. 小明为什么走进办公室？",
        "A. 交作业。 B. 向老师说明情况。",
        "2. 老师最后做了什么？",
        "A. 批评小明。 B. 一起制定计划。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]


def test_admin_prelude_then_chinese_passage_starting_with_reading_remains_material():
    lines = _lines([
        "注意事项",
        "1. 本试卷为笔试，考试时间90分钟。",
        "请将答案填写在答题卡上。",
        "一、阅读理解",
        "阅读是我们获取知识的重要途径，也是认识世界、思考生活的一种方式。",
        "当我们读到一本好书时，往往会与书中的人物产生共鸣，并重新审视自己的选择。",
        "因此，坚持阅读不仅能丰富语言积累，也能让人在面对困难时保持冷静和理性，"
        "这种习惯需要长期坚持，并且会让人受益终身。",
        "1. 文章认为阅读有什么作用？",
        "A. 获取知识、认识世界。 B. 增加作业。",
        "2. 读好书时人们常常会怎样？",
        "A. 产生共鸣。 B. 忘记生活。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    unit = out["composite_units"][0]
    assert unit["classification"]["basis"] == ["B"]
    assert unit["material_lines"] == [5, 7]
    assert "阅读是我们获取知识" in (out["questions"][0].get("material_text") or "")


def test_chinese_passage_containing_exam_time_is_not_an_admin_anchor():
    lines = _lines([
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
    assert out["composite_units"][0]["classification"]["basis"] == ["B"]
    assert "考试时间安排" in (out["questions"][0].get("material_text") or "")


def test_admin_prelude_then_chinese_passage_starting_with_class_is_material():
    lines = _lines([
        "注意事项",
        "1. 本试卷为笔试，考试时间90分钟。",
        "请将答案填写在答题卡上。",
        "一、阅读理解",
        "我们班级最近开展了一次关于阅读的讨论，大家轮流分享自己的读书方法。",
        "有的同学喜欢在安静的图书馆里阅读，有的同学则习惯在睡前读几页书。",
        "经过讨论，大家一致认为坚持阅读能够开阔视野，也能让人更加专注，"
        "这次活动让每个同学都找到了适合自己的阅读节奏。",
        "1. 文章主要讨论了什么？",
        "A. 班级阅读活动。 B. 体育比赛。",
        "2. 同学们分享的主题是什么？",
        "A. 读书方法。 B. 旅行计划。",
    ])
    out = segment.segment(lines, "语文")
    assert len(out["composite_units"]) == 1
    unit = out["composite_units"][0]
    assert unit["classification"]["basis"] == ["B"]
    assert unit["material_lines"] == [5, 7]
    assert "我们班级最近" in (out["questions"][0].get("material_text") or "")
