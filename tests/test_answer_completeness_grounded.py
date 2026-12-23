"""PP-ANS-2: answer completeness must follow per-slot source anchorability."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from reslice_pipeline import _grounded_answer_verdict  # noqa: E402


LINES = [
    "",  # 1
    "17.【答案】(1) $ \\frac{3\\sqrt{10}}{10} $",  # 2
    "",  # 3
    "（2）6",  # 4
    "",  # 5
    "【详解】...",  # 6
]


def _unit(answers, sub_questions=None, answer_lines=(2, 4), explanation_lines=(6, 6)):
    return {
        "unit_id": "U17",
        "answer_lines": list(answer_lines),
        "explanation_lines": list(explanation_lines),
        "answers": answers,
        "sub_questions": sub_questions or [],
    }


def test_all_slots_grounded_is_full():
    u = _unit(
        [
            {"slot_id": "(1)#1", "status": "resolved", "value_text": "$ \\frac{3\\sqrt{10}}{10} $"},
            {"slot_id": "(2)#1", "status": "resolved", "value_text": "6"},
        ],
        [{"sub_id": "S1"}, {"sub_id": "S2"}],
    )
    assert _grounded_answer_verdict(u, LINES) == "full"


def test_unlocatable_value_falls_back_to_previous_rule():
    u = _unit([{"slot_id": "(1)#1", "status": "resolved", "value_text": "与源文无关的内容"}])
    assert _grounded_answer_verdict(u, LINES) is None


def test_missing_slot_is_partial_not_full():
    u = _unit(
        [
            {"slot_id": "(1)#1", "status": "resolved", "value_text": "6"},
            {"slot_id": "(2)#1", "status": "missing", "value_text": None},
        ],
        [{"sub_id": "S1"}, {"sub_id": "S2"}],
    )
    assert _grounded_answer_verdict(u, LINES) == "partial"


def test_all_slots_missing_is_unknown():
    u = _unit([{"slot_id": "(1)#1", "status": "missing", "value_text": None}])
    assert _grounded_answer_verdict(u, LINES) == "unknown"


def test_placeholder_value_is_not_accepted_as_full():
    u = _unit([{"slot_id": "(3)#1", "status": "resolved", "value_text": "图片答案"}])
    # image answers cannot be expressed as text yet -> fail closed to partial
    assert _grounded_answer_verdict(u, LINES) == "partial"


def test_fewer_slots_than_subquestions_is_partial():
    u = _unit(
        [{"slot_id": "(1)#1", "status": "resolved", "value_text": "6"}],
        [{"sub_id": "S1"}, {"sub_id": "S2"}, {"sub_id": "S3"}],
    )
    assert _grounded_answer_verdict(u, LINES) == "partial"


def test_no_answers_returns_none():
    assert _grounded_answer_verdict(_unit([]), LINES) is None
