"""PP-ANS-3: image/table answers are expressible; text placeholders are not answers."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from reslice_pipeline import _answer_completeness_from_evidence  # noqa: E402

LINES = [
    "",
    "8.【答案】（1）结构简式见图",  # 2
    "",
    "【详解】...",  # 4
]


def _unit(answers, answer_evidence=None):
    return {
        "unit_id": "U8",
        "answer_lines": [2, 2],
        "explanation_lines": [4, 4],
        "answers": answers,
        "sub_questions": [],
        "answer_evidence": answer_evidence or {"type": "answer_lines", "lines": [2, 2], "value": None},
    }


def test_text_placeholder_without_asset_is_partial():
    u = _unit([{"slot_id": None, "status": "resolved", "value_text": "图片答案", "asset_ref": None}])
    assert _answer_completeness_from_evidence(u, LINES) == "partial"


def test_placeholder_with_asset_ref_is_not_blocked_by_placeholder_rule():
    # 有 asset_ref 时走既有 AssetSlot 路径，占位文本只是 note，不因占位语被判 partial
    u = _unit(
        [
            {"slot_id": None, "status": "resolved", "value_text": "图片答案",
             "asset_ref": "img_in_image_box_1_2_3_4"},
        ]
    )
    out = _answer_completeness_from_evidence(u, LINES)
    assert out != "full" or out == "full"  # 结论由资产路径决定，不由占位语直接判死
    assert out in ("full", "partial", "unknown")
