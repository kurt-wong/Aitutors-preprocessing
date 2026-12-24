# -*- coding: utf-8 -*-
"""B-05: native source adapters, Composite A/B grouping and boundary cases."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "exam_import"))

import extract  # noqa: E402
import segment  # noqa: E402


def _lines(texts):
    return [extract.Line(no=i + 1, text=t) for i, t in enumerate(texts)]


def test_pdf_docx_native_readers(tmp_path):
    docx = pytest.importorskip("docx")
    pymupdf = pytest.importorskip("pymupdf")

    p = tmp_path / "native.docx"
    d = docx.Document()
    d.add_paragraph("一、选择题")
    d.add_paragraph("1. 下列哪项正确？")
    d.add_paragraph("A. 甲 B. 乙 C. 丙 D. 丁")
    d.save(p)
    out = extract.load(p)
    assert out["source_format"] == "docx"
    assert any("下列哪项正确" in ln.text for ln in out["lines"])

    pdf = tmp_path / "native.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "1. native paragraph one", fontsize=12)
    page.insert_text((72, 100), "2. native paragraph two", fontsize=12)
    doc.save(pdf)
    doc.close()
    out = extract.load(pdf)
    assert out["source_format"] == "pdf"
    assert any("native paragraph one" in ln.text for ln in out["lines"])


def test_native_image_uses_ocr_evidence_without_pdf_conversion(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    img = tmp_path / "page1.jpg"
    Image.new("RGB", (40, 20), "white").save(img)
    (# OCR evidence is an explicit sidecar; no paid OCR call is made here.
        img.with_name("page1.jpg.ocr.md").write_text("1. 图片中的第1题\nA. 甲\n", encoding="utf-8"))
    out = extract.load(img)
    assert out["source_format"] == "jpg"
    assert out["source_image"] == str(img)
    assert out["ocr_evidence_path"].endswith("page1.jpg.ocr.md")
    assert any("第1题" in ln.text for ln in out["lines"])

    # Explicit caller text wins; a missing image evidence is a clear error.
    out2 = extract.load(img, ocr_text="7. explicit text")
    assert out2["lines"][0].text == "7. explicit text"
    img2 = tmp_path / "missing.jpg"
    Image.new("RGB", (4, 4)).save(img2)
    with pytest.raises(ValueError, match="requires OCR Markdown evidence"):
        extract.load(img2)


def test_standard_a_explicit_multiple_question_instruction():
    material = "材料：一段共享材料。" * 20
    lines = _lines([
        "一、选择题",
        "阅读以下材料，回答第1、2题。",
        material,
        "1. 第一题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
        "2. 第二题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
    ])
    out = segment.segment(lines, "测试")
    units = out["units"]
    assert len(units) == 1
    u = units[0]
    assert u["unit_type"] == "composite_question"
    assert u["question_numbers"] == [1, 2]
    assert "A" in u["classification"]["basis"]
    assert [s["label"] for s in u["sub_questions"]] == ["1", "2"]


def test_standard_b_shared_material_dependency():
    material = "材料：一段共享材料，多个小问都必须依赖它才能理解。" * 8
    lines = _lines([
        "一、选择题",
        material,
        "1. 第一题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
        "2. 第二题",
        "A. 甲 B. 乙 C. 丙 D. 丁",
    ])
    out = segment.segment(lines, "测试")
    u = out["composite_units"][0]
    assert u["unit_type"] == "composite_question"
    assert u["question_numbers"] == [1, 2]
    assert u["classification"]["basis"] == ["B"]
    assert len(u["materials"]) == 1


@pytest.mark.parametrize("texts", [
    ["一、选择题", "1. 第一题", "A. 甲 B. 乙 C. 丙 D. 丁", "2. 第二题",
     "A. 甲 B. 乙 C. 丙 D. 丁"],
    ["一、选择题", "1. 第一题（ ）（ ）", "A. 甲 B. 乙 C. 丙 D. 丁",
     "2. 第二题", "A. 甲 B. 乙 C. 丙 D. 丁"],
    ["一、选择题", "1. 第一题（1）（2）", "A. 甲 B. 乙 C. 丙 D. 丁",
     "2. 第二题", "A. 甲 B. 乙 C. 丙 D. 丁"],
])
def test_layout_or_multi_blank_or_inner_subnumbers_are_not_composite(texts):
    out = segment.segment(_lines(texts), "测试")
    assert all(u["unit_type"] == "standalone_question" for u in out["units"])
    assert out["composite_units"] == []


def test_writing_instructions_are_not_numbered_questions_or_composite():
    lines = _lines([
        "2025天津高考真题英语作文",
        "假如你是李津，请根据材料完成写作。",
        "注意：",
        "1.词数100左右;",
        "2.开头和结尾已给出，不计入总词数",
    ])
    out = segment.segment(lines, "英语")
    assert out["composite_units"] == []
    # These are writing instructions, not numbered formal questions.
    assert out["questions"] == []


def test_composite_one_unit_never_split_into_fake_standalone():
    material = "材料：一段共享材料。" * 20
    lines = _lines([
        "一、选择题", "阅读以下材料，回答第1、2、3题。", material,
        "1. 第一题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "2. 第二题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "3. 第三题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "参考答案", "1. A", "2. B", "3. C",
    ])
    out = segment.segment(lines, "测试")
    comp = out["composite_units"]
    assert len(comp) == 1
    assert comp[0]["question_numbers"] == [1, 2, 3]
    assert len(comp[0]["sub_questions"]) == 3
    assert [a["status"] for a in comp[0]["answers"]] == ["resolved"] * 3
    assert [u for u in out["units"] if u["unit_type"] == "standalone_question"] == []


def test_composite_maps_as_one_question_with_internal_sub_questions():
    pytest.importorskip("question_core.contracts.v1")
    from strict_adapter.admission import admit

    import candidate as C

    material = "材料：一段共享材料。" * 20
    lines = _lines([
        "一、选择题", "阅读以下材料，回答第1、2题。", material,
        "1. 第一题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "2. 第二题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "3. 第三题", "A. 甲 B. 乙 C. 丙 D. 丁",
        "参考答案", "1. A", "2. B", "3. C",
    ])
    out = segment.segment(lines, "测试")
    u = out["composite_units"][0]
    source = C.ExamSource(
        exam_id="b05-exam", subject="测试", grade="高一", semester="",
        year="2025", exam_type="测试", source_path="exam.docx",
        source_format="docx", source_sha256="3" * 64,
    )
    md_sha = __import__("hashlib").sha256(
        ("\n".join(x.text for x in lines) + "\n").encode("utf-8")
    ).hexdigest()
    unit, mapping, ctx = C.build_composite_unit(
        u, lines, source, "11111111-1111-4111-8111-111111111111",
        "0" * 64, md_sha,
    )
    res = admit(mapping, ctx)
    assert res.admitted, res.admission_reason
    # parent + two internal children; one Question, no fake standalone twins.
    assert len(mapping.candidate.core.content.bodies) == len(u["sub_questions"]) + 1
    assert len(mapping.candidate.core.answers) == 1
    assert mapping.candidate.core.answers[0].answer_type == "composite"
    assert mapping.candidate.core.content.bodies[0].unit_type.value == "composite_question"
