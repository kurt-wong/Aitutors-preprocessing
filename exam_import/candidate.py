# -*- coding: utf-8 -*-
"""DOCX/PDF exam -> QCore Candidate/Admission bridge.

This module is a *strict adapter* for the line-oriented exam plane produced by
``extract.py`` / ``segment.py``.  It declares the source structure in a
Manifest, constructs contract-valid ``PreprocessingCandidate`` objects and
routes them through the existing ``strict_adapter.admission.admit`` +
``strict_adapter.ingest.persist_mapping`` machinery (content audit included).

It never writes QCore directly and never fabricates answers: a question whose
source structure is not fully observable is not submitted for admission.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from question_core.contracts.v1 import (
    AnswerCompleteness,
    AnswerEvidenceKind,
    CandidateCore,
    Completeness,
    EvidenceBundle,
    EvidenceRecord,
    EvidenceRole,
    IngestionIdentity,
    InputHashes,
    Material,
    MultiChoiceAnswer,
    OptionItem,
    PreprocessingCandidate,
    PreprocessingSource,
    PreprocessingUnitRef,
    QuestionBody,
    QuestionContent,
    QuestionType,
    Revision,
    SingleChoiceAnswer,
    SourceDocumentRef,
    SourceKind,
    SourceLocator,
    SourceRef,
    StrictAnswerDeclaration,
    TextBlock,
    UnitType,
    build_section_id,
    derive_identity_key,
    new_id,
)
from question_core.contracts.v1.idempotency import IdentityAnchor
from strict_adapter.admission import admit
from strict_adapter.ingest import persist_mapping
from strict_adapter.mapper import MappingContext, UnitMapping

ADAPTER_VERSION = "exam-import/1.0.0"

# The existing importer looks candidates up with the package-level adapter
# version constant.  Keep that lookup aligned with this adapter's version so
# a re-run is recognised as a duplicate instead of re-inserting the candidate.
import strict_adapter.ingest as _ingest  # noqa: E402

_ingest.ADAPTER_VERSION = ADAPTER_VERSION

CHOICE_TYPES = {"single_choice", "multi_choice"}
BLOCKING_FLAGS = {
    "missing_answer",
    "contains_image",
    "composite",
    "no_stem",
    "options_less_than_4",
    "answer_not_single",
}


@dataclass
class ExamSource:
    exam_id: str
    subject: str
    grade: str
    semester: str
    year: str
    exam_type: str
    source_path: str
    source_format: str
    source_sha256: str
    pdf_path: str | None = None
    pdf_sha256: str | None = None


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _norm(text: str) -> str:
    return "".join((text or "").split())


def gate_reasons(q: dict, lines: list[Any]) -> list[str]:
    """Deterministic publish gate for this first exam-import release.

    Only standalone single/multi-choice questions whose complete text plane is
    observable (no images/tables, no composite sub-questions, no missing
    options/answers) are admitted.  Everything else stays a candidate with an
    explicit reason.
    """
    reasons: list[str] = []
    if q.get("qtype") not in CHOICE_TYPES:
        reasons.append("non_choice")
    if q.get("flags"):
        for f in q["flags"]:
            if f in BLOCKING_FLAGS:
                reasons.append(f)
    if len(q.get("options") or []) != 4:
        reasons.append("option_count")
    answer = (q.get("answer") or "").strip().upper()
    letters = [c for c in answer if c.isalpha() and c in "ABCDEFGH"]
    if not letters:
        reasons.append("answer_not_letter")
    if q.get("qtype") == "single_choice":
        if not __import__("re").fullmatch(r"[A-H]", answer):
            reasons.append("answer_not_single_letter")
        if len(set(letters)) != 1:
            reasons.append("single_answer_not_one")
    elif q.get("qtype") == "multi_choice":
        if not __import__("re").fullmatch(r"[A-H]{2,4}", answer):
            reasons.append("answer_not_letter_set")
        if len(set(letters)) < 2:
            reasons.append("multi_answer_too_few")
    labels = {o["label"] for o in q.get("options") or []}
    if labels and not set(letters) <= labels:
        reasons.append("answer_option_mismatch")
    for o in q.get("options") or []:
        if not (o.get("text") or "").strip(" .．、:：;；,，()（）"):
            reasons.append("empty_option")
            break
    if len(_norm(q.get("stem_text") or "")) < 5:
        reasons.append("stem_too_short")

    # every declared source line in the question's own range must be plain text
    start = q.get("stem_start")
    end = max(q.get("stem_end") or 0, q.get("option_end") or 0)
    if start and end:
        for i in range(int(start), int(end) + 1):
            ln = lines[i - 1] if i - 1 < len(lines) else None
            if ln is None:
                reasons.append("line_out_of_range")
                break
            if getattr(ln, "kind", "text") != "text" or getattr(ln, "images", None):
                reasons.append("non_text_source_line")
                break
    # shared material must also be fully textual (figures/tables are not yet
    # carried by the asset pipeline)
    material_lines = q.get("material_lines")
    if material_lines:
        for i in range(int(material_lines[0]), int(material_lines[1]) + 1):
            ln = lines[i - 1] if i - 1 < len(lines) else None
            if ln is not None and (getattr(ln, "kind", "text") != "text"
                                   or getattr(ln, "images", None)):
                reasons.append("non_text_material")
                break
    return sorted(set(reasons))


def gate_composite_reasons(unit: dict, lines: list[Any]) -> list[str]:
    """Deterministic gate for one complete composite unit.

    A composite is one Question: all sub-questions must be observed with
    answers and must not require unmodeled image/table assets.  The unit is
    never split into fake standalone questions, and a missing answer produces
    a review/pending state rather than expanding the block to the whole batch.
    """
    reasons: list[str] = []
    subs = unit.get("sub_questions") or []
    if not subs:
        reasons.append("composite_without_subquestions")
    if any((a.get("status") != "resolved" or not (a.get("value_text") or "").strip())
           for a in (unit.get("answers") or [])):
        reasons.append("composite_answer_missing")
    if len(unit.get("answers") or []) != len(subs):
        reasons.append("composite_answer_count_mismatch")
    ranges: list[tuple[int, int]] = []
    if unit.get("questions_lines"):
        ranges.append(tuple(unit["questions_lines"]))  # type: ignore[arg-type]
    for m in unit.get("materials") or []:
        if m.get("line_start") and m.get("line_end"):
            ranges.append((int(m["line_start"]), int(m["line_end"])))
    for start, end in ranges:
        if start < 1 or end < start or end > len(lines):
            reasons.append("line_out_of_range")
            continue
        for i in range(start, end + 1):
            ln = lines[i - 1]
            if getattr(ln, "kind", "text") != "text" or getattr(ln, "images", None):
                reasons.append("non_text_source_line")
                break
    return sorted(set(reasons))


def _text_block(ln: Any, i: int) -> TextBlock:
    return TextBlock(text=ln.text, line_start=i, line_end=i)


def unit_summary(q: dict) -> dict:
    """Manifest unit declaration for one parsed question (no contract objects)."""
    num = int(q["number"])
    unit_id = f"Q{num}"
    section = q.get("section") or ""
    stem_start = int(q["stem_start"])
    stem_end = int(q["stem_end"] or q["stem_start"])
    option_lines = [(o["line_start"], o["line_end"]) for o in q.get("options") or []]
    option_start = min((a for a, _ in option_lines), default=0)
    option_end = max((b for _, b in option_lines), default=0)
    material_lines = q.get("material_lines")
    ans_lines = q.get("answer_lines")
    unit_start = stem_start
    unit_end = max(stem_end, option_end)
    return {
        "unit_id": unit_id,
        "unit_type": "standalone_question",
        "question_numbers": [num],
        "printed_number": str(num),
        "original_question_type": q["qtype"],
        "section": section,
        "stem_lines": [stem_start, stem_end],
        "options_lines": [option_start, option_end] if option_lines else None,
        "options": [
            {"label": o["label"], "start_line": int(o["line_start"]),
             "end_line": int(o["line_end"])}
            for o in q.get("options") or []
        ],
        "questions_lines": [unit_start, unit_end],
        "material_lines": list(material_lines) if material_lines else None,
        "answer_lines": list(ans_lines) if ans_lines else None,
        "answers": [{"slot_id": f"{num}#1", "value_text": q.get("answer") or "",
                     "evidence_lines": list(ans_lines) if ans_lines else None,
                     "status": "resolved"}],
        "answer_completeness": "full",
    }


def build_unit(
    q: dict,
    lines: list[Any],
    source: ExamSource,
    run_id: str,
    manifest_sha: str,
    md_sha: str,
    material_skip_lines: set[int] | None = None,
) -> tuple[dict, UnitMapping, MappingContext]:
    """Build one manifest unit + contract Candidate + mapping context."""
    num = int(q["number"])
    unit_id = f"Q{num}"
    section = q.get("section") or ""
    stem_start = int(q["stem_start"])
    stem_end = int(q["stem_end"] or q["stem_start"])
    option_lines = [(o["line_start"], o["line_end"]) for o in q.get("options") or []]
    option_start = min((a for a, _ in option_lines), default=0)
    option_end = max((b for _, b in option_lines), default=0)
    material_lines = q.get("material_lines")
    # The audit unit range is the question's own printed lines (stem+options).
    # Shared reading material is declared separately and may sit above the
    # unit; including it in questions_lines would merge earlier questions into
    # this unit's coverage window.
    unit_start = stem_start
    unit_end = max(stem_end, option_end)
    declared = " ".join(lines[i - 1].text for i in range(unit_start, unit_end + 1) if lines[i - 1].text.strip())

    # ---- stem blocks (one per non-empty source line, option lines excluded)
    stem_blocks: list[TextBlock] = []
    for i in range(stem_start, stem_end + 1):
        ln = lines[i - 1]
        if not ln.text.strip():
            continue
        if any(a <= i <= b for a, b in option_lines):
            continue
        block_text = ln.text
        # Inline options on the stem line: keep the stem part only so the
        # question does not show its options twice.
        if any(o["line_start"] == i for o in q.get("options") or []):
            m = __import__("re").search(r"(?:^|\s)[A-H][.．、]\s*", block_text)
            if m and m.start() > 0:
                block_text = block_text[:m.start()].strip()
        if not block_text:
            continue
        stem_blocks.append(TextBlock(text=block_text, line_start=i, line_end=i))
    if not stem_blocks:
        raise ValueError("empty stem")

    # ---- options
    options: list[OptionItem] = []
    for o in q.get("options") or []:
        a, b = int(o["line_start"]), int(o["line_end"])
        # option text without its printed label, traceable to the option line
        block_text = o["text"].strip()
        if not block_text:
            raise ValueError("empty option")
        options.append(
            OptionItem(
                label=o["label"],
                blocks=(TextBlock(text=block_text, line_start=a, line_end=b),),
                line_start=a,
                line_end=b,
            )
        )

    # ---- material (reading passage / shared stimulus)
    materials: list[Material] = []
    material_ids: tuple[str, ...] = ()
    if material_lines:
        ms, me = int(material_lines[0]), int(material_lines[1])
        mblocks = tuple(
            _text_block(lines[i - 1], i)
            for i in range(ms, me + 1)
            if lines[i - 1].text.strip()
            and (not material_skip_lines or i not in material_skip_lines)
        )
        if mblocks:
            mid = f"{unit_id}-M"
            materials.append(Material(material_id=mid, blocks=mblocks,
                                      line_start=ms, line_end=me))
            material_ids = (mid,)

    qtype = QuestionType(q["qtype"])
    body = QuestionBody(
        local_id=unit_id,
        question_type=qtype,
        printed_number=str(num),
        stem_blocks=tuple(stem_blocks),
        options=tuple(options),
        material_ids=material_ids,
        unit_type=UnitType.STANDALONE_QUESTION,
    )

    letters = sorted({c for c in (q.get("answer") or "").upper() if c in "ABCDEFGH"})
    if qtype == QuestionType.MULTI_CHOICE:
        answer_obj = MultiChoiceAnswer(
            answer_value=tuple(letters),
            answer_display="".join(letters),
            evidence_kind=AnswerEvidenceKind.ANSWER_LINES,
            completeness=AnswerCompleteness.FULL,
        )
    else:
        answer_obj = SingleChoiceAnswer(
            answer_value=letters[0],
            answer_display=letters[0],
            evidence_kind=AnswerEvidenceKind.ANSWER_LINES,
            completeness=AnswerCompleteness.FULL,
        )

    explanation_blocks: tuple[TextBlock, ...] = ()
    expl_lines = q.get("explanation_lines")
    if expl_lines:
        blocks = []
        for i in range(int(expl_lines[0]), int(expl_lines[1]) + 1):
            ln = lines[i - 1]
            text = ln.text
            if i == int(expl_lines[0]):
                m = __import__("re").search(
                    r"【\s*(?:解析|详解|分析|点睛|考点|解答)\s*】", text
                )
                if m:
                    # keep only the text after the marker: the marker itself is
                    # layout furniture, the remaining text stays verbatim.
                    text = text[m.end():].strip()
            if text.strip():
                blocks.append(TextBlock(text=text, line_start=i, line_end=i))
        explanation_blocks = tuple(blocks)
    ans_lines = q.get("answer_lines")
    ev = EvidenceRecord(
        target_path="/answers/0/answer_value",
        evidence_role=EvidenceRole.ANSWER,
        source=SourceRef(source_id=source.exam_id, source_kind=SourceKind.SOURCE_MARKDOWN,
                         content_hash=md_sha,
                         locator_uri=f"{source.exam_id}.md"),
        locators=(SourceLocator(kind="line_range",
                                line_start=int(ans_lines[0]) if ans_lines else stem_start,
                                line_end=int(ans_lines[1]) if ans_lines else stem_end),),
        raw_value=(q.get("answer") or "").strip(),
        source_region="answer_area",
    )
    evidence_records = [ev]
    if explanation_blocks and expl_lines:
        evidence_records.append(EvidenceRecord(
            target_path="/explanation_blocks/0",
            evidence_role=EvidenceRole.EXPLANATION,
            source=SourceRef(source_id=source.exam_id,
                             source_kind=SourceKind.EXPLANATION_PROSE,
                             content_hash=md_sha,
                             locator_uri=f"{source.exam_id}.md"),
            locators=(SourceLocator(kind="line_range",
                                    line_start=int(expl_lines[0]),
                                    line_end=int(expl_lines[1])),),
            raw_value=explanation_blocks[0].text[:200],
            source_region="explanation_area",
        ))

    content = QuestionContent(
        bodies=(body,),
        materials=tuple(materials),
        assets=(),
    )
    identity_fingerprint = sha256_text(
        f"{source.exam_id}|{num}|{_norm(q.get('stem_text') or '')[:200]}"
    )[:40]
    anchor = IdentityAnchor(
        paper_segment_id=source.exam_id,
        section_id=build_section_id(section, 1),
        question_numbers=(num,),
        source_hash=source.source_sha256,
    )
    hashes = InputHashes(
        manifest_hash=manifest_sha,
        source_md_hash=md_sha,
        source_pdf_hash=source.pdf_sha256,
    )
    ingestion = IngestionIdentity(
        candidate_idempotency_key=derive_identity_key(anchor),
        adapter_version=ADAPTER_VERSION,
        input_hashes=hashes,
        ingestion_run_id=UUID(run_id) if run_id else uuid4(),
    )
    core = CandidateCore(
        question_type=qtype,
        content=content,
        answers=(answer_obj,),
        evidence=EvidenceBundle(records=tuple(evidence_records)),
        completeness=Completeness.COMPLETE,
        identity_fingerprint=identity_fingerprint,
        ingestion=ingestion,
        created_by="exam-import",
    )
    unit_ref = PreprocessingUnitRef(
        unit_id=unit_id,
        unit_type=UnitType.STANDALONE_QUESTION,
        question_numbers=(num,),
        original_question_type=q["qtype"],
        section=section or None,
        printed_number=str(num),
        stem_lines=(stem_start, stem_end),
        options_lines=(option_start, option_end) if option_lines else None,
        answer_lines=tuple(ans_lines) if ans_lines else None,
        material_lines=tuple(material_lines) if material_lines else None,
    )
    src = PreprocessingSource(
        source_document_id=source.exam_id,
        manifest_ref=SourceDocumentRef(doc_role="manifest", content_hash=manifest_sha,
                                       locator_uri=f"{source.exam_id}.manifest.json"),
        source_md_ref=SourceDocumentRef(doc_role="source_markdown", content_hash=md_sha,
                                        locator_uri=f"{source.exam_id}.md"),
        source_pdf_ref=(
            SourceDocumentRef(doc_role="source_pdf", content_hash=source.pdf_sha256,
                              locator_uri=source.pdf_path)
            if source.pdf_sha256 and source.pdf_path else None
        ),
        unit=unit_ref,
        grade=source.grade,
        subject=source.subject,
        answer_declaration=StrictAnswerDeclaration(
            attribution="declared",
            evidence_kind="answer_lines",
            declared_value=(q.get("answer") or "").strip(),
            completeness=Completeness.COMPLETE,
        ),
    )
    candidate = PreprocessingCandidate(core=core, source=src)

    # content hash must equal the revision canonical hash (admission invariant)
    tmp = Revision.create(
        question_id=new_id(),
        revision_number=1,
        question_type=qtype,
        content=content,
        answers=(answer_obj,),
        explanation_blocks=explanation_blocks,
    )
    mapping = UnitMapping(
        unit_id=unit_id,
        candidate=candidate,
        explanation_blocks=explanation_blocks,
        content_hash=tmp.content_hash,
        completeness="complete",
        instance_fields={
            "printed_number": str(num),
            "question_numbers": (num,),
            "section": section or None,
            "line_start": unit_start,
            "line_end": unit_end,
        },
        state_plan="approve_publish",
        log={"adapter": ADAPTER_VERSION},
        identity_anchor=anchor.as_dict(),
    )

    unit = unit_summary(q)
    unit["status"] = "READY_FOR_ADMISSION"

    ctx = MappingContext(
        lines=[ln.text for ln in lines],
        manifest={"units": [unit], "grade": source.grade, "subject": source.subject},
        manifest_path=f"{source.exam_id}.manifest.json",
        manifest_name=f"{source.exam_id}.manifest.json",
        source_md_path=f"{source.exam_id}.md",
        source_md_name=f"{source.exam_id}.md",
        source_pdf_name=Path(source.pdf_path).name if source.pdf_path else Path(source.source_path).name,
        annotated_md_name="",
        manifest_sha=manifest_sha,
        source_md_sha=md_sha,
        source_pdf_sha=source.pdf_sha256 or "",
        annotated_md_sha="",
        manifest_bytes=0,
        source_md_bytes=0,
        source_pdf_bytes=0,
        annotated_md_bytes=0,
        paper_id=source.exam_id,
        paper_segment_id=source.exam_id,
        subject=source.subject,
        run_id=run_id,
        source_pdf_path=source.pdf_path or source.source_path,
    )
    return unit, mapping, ctx


def build_composite_unit(
    unit: dict,
    lines: list[Any],
    source: ExamSource,
    run_id: str,
    manifest_sha: str,
    md_sha: str,
) -> tuple[dict, UnitMapping, MappingContext]:
    """Map one complete composite Manifest unit through the formal mapper.

    The mapper owns deterministic structural mapping and content audit; this
    function only supplies the reviewed source context.  No sub-question is
    split into an independent Candidate/Question.
    """
    from strict_adapter.mapper import map_unit

    ctx = MappingContext(
        lines=[ln.text for ln in lines],
        manifest={"units": [unit], "grade": source.grade, "subject": source.subject},
        manifest_path=f"{source.exam_id}.manifest.json",
        manifest_name=f"{source.exam_id}.manifest.json",
        source_md_path=f"{source.exam_id}.md",
        source_md_name=f"{source.exam_id}.md",
        source_pdf_name=Path(source.source_path).name,
        annotated_md_name="",
        manifest_sha=manifest_sha,
        source_md_sha=md_sha,
        source_pdf_sha=source.pdf_sha256 or "",
        annotated_md_sha="",
        manifest_bytes=0,
        source_md_bytes=0,
        source_pdf_bytes=0,
        annotated_md_bytes=0,
        paper_id=source.exam_id,
        paper_segment_id=source.exam_id,
        subject=source.subject,
        run_id=run_id,
        source_pdf_path=source.pdf_path or source.source_path,
    )
    mapping = map_unit(unit, ctx)
    unit["status"] = "READY_FOR_ADMISSION" if not gate_composite_reasons(unit, lines) else "NEEDS_REVIEW"
    return unit, mapping, ctx


def build_manifest_unit(
    unit: dict,
    lines: list[Any],
    source: ExamSource,
    run_id: str,
    manifest_sha: str,
    md_sha: str,
) -> tuple[dict, UnitMapping, MappingContext]:
    """Map a standalone or composite Manifest unit through the formal mapper.

    Used by the LLM Question Understanding path; the mapper still owns
    deterministic structural mapping and the content audit.
    """
    from strict_adapter.mapper import map_unit

    ctx = MappingContext(
        lines=[ln.text for ln in lines],
        manifest={"units": [unit], "grade": source.grade, "subject": source.subject},
        manifest_path=f"{source.exam_id}.manifest.json",
        manifest_name=f"{source.exam_id}.manifest.json",
        source_md_path=f"{source.exam_id}.md",
        source_md_name=f"{source.exam_id}.md",
        source_pdf_name=Path(source.source_path).name,
        annotated_md_name="",
        manifest_sha=manifest_sha,
        source_md_sha=md_sha,
        source_pdf_sha=source.pdf_sha256 or "",
        annotated_md_sha="",
        manifest_bytes=0,
        source_md_bytes=0,
        source_pdf_bytes=0,
        annotated_md_bytes=0,
        paper_id=source.exam_id,
        paper_segment_id=source.exam_id,
        subject=source.subject,
        run_id=run_id,
        source_pdf_path=source.pdf_path or source.source_path,
    )
    mapping = map_unit(unit, ctx)
    return unit, mapping, ctx


def admit_unit(repo, mapping: UnitMapping, ctx: MappingContext) -> dict:
    """Run the existing admission gate + persistence for one unit."""
    result = admit(mapping, ctx)
    out = {
        "unit_id": result.unit_id,
        "admitted": result.admitted,
        "reason": result.admission_reason,
        "review_state": result.review_state,
        "publication_state": result.publication_state,
        "question_id": result.question_id,
        "revision_id": result.revision_id,
        "content_hash": result.content_hash,
    }
    if result.admitted:
        out["persist"] = persist_mapping(repo, mapping, result, paper_id=ctx.paper_id)
    return out


def publish_question(repo, question_id, acted_by: str = "exam-import") -> dict:
    """Approve + publish the current revision through the state machine.

    Only called for candidates that already passed the deterministic publish
    gate and the formal content audit; the state transition still enforces
    completeness/hash/conflict rules.
    """
    from question_core.contracts.v1.state import approve_revision, publish_revision

    qid = UUID(str(question_id)) if not isinstance(question_id, UUID) else question_id
    snapshot = repo.get_current_state(qid)
    if snapshot is None:
        return {"published": False, "reason": "no state"}
    if snapshot.publication.value == "published":
        return {"published": True, "reason": "already published"}
    if snapshot.review.value != "approved":
        approved = approve_revision(
            snapshot, approved_by=acted_by, content_hash=snapshot.content_hash,
            note="exam-import deterministic gate: choice question, complete answer, text-complete source",
        )
        repo.append_state_snapshot(qid, approved)
        snapshot = approved
    published = publish_revision(
        snapshot, acted_by=acted_by, content_hash=snapshot.content_hash,
        note="exam-import admission batch publication",
    )
    repo.append_state_snapshot(qid, published)
    return {"published": True, "question_id": str(qid),
            "revision_id": str(published.revision_id)}
