# -*- coding: utf-8 -*-
"""Source extraction for grade-10 teacher-version exam documents.

Two readers produce a *line-addressable* canonical text plane:

* DOCX  -- paragraphs and table rows in document order, with image refs
* PDF   -- text-layer lines per page (PyMuPDF), header/footer filtered

The canonical lines are the traceability plane for the QCore Strict Adapter:
every content block later carries a (line_start, line_end) range into it.
No source file is ever modified.
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

try:  # python-docx >= 1.x
    from docx.oxml.ns import nsmap  # noqa: F401
except Exception:  # pragma: no cover
    pass

_A_BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
_R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}


@dataclass
class Line:
    no: int
    text: str
    page: int | None = None
    kind: str = "text"          # text | table | media
    images: list[str] = field(default_factory=list)
    source: str = "docx"        # docx | pdf
    raw: str | None = None


def iter_block_items(doc):
    body = doc.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, doc)
        elif child.tag == qn("w:tbl"):
            yield Table(child, doc)


def _para_images(p: Paragraph, part) -> list[str]:
    out: list[str] = []
    for blip in p._p.iter(_A_BLIP):
        rid = blip.get(_R_EMBED)
        if not rid:
            continue
        try:
            target = part.rels[rid].target_part
            out.append(str(target.partname).lstrip("/"))
        except Exception:
            continue
    return out


def _cell_text(cell) -> str:
    parts = [p.text.strip() for p in cell.paragraphs if p.text.strip()]
    text = " ".join(parts)
    # Word line breaks inside a cell are layout, not source lines; a newline
    # here would desynchronise the canonical line plane (index vs source.md).
    return re.sub(r"[\n\r\u000b\u000c\u2028\u2029]+", " ", text).strip()


def _table_lines(t: Table) -> list[tuple[str, list[str]]]:
    rows: list[tuple[str, list[str]]] = []
    for row in t.rows:
        seen_tc = set()
        texts: list[str] = []
        for cell in row.cells:
            tc_id = id(cell._tc)
            if tc_id in seen_tc:
                continue
            seen_tc.add(tc_id)
            txt = _cell_text(cell)
            if txt:
                texts.append(txt)
        if texts:
            rows.append((" | ".join(texts), []))
    return rows


def docx_lines(path: str | Path) -> dict[str, Any]:
    """Extract canonical lines from a DOCX.

    ``degraded`` marks documents whose structure is a PDF-to-Word layout
    conversion (tables used as page layout, duplicated merged cells): their
    paragraph order is not trustworthy and PDF text is preferred when the PDF
    has a usable text layer.
    """
    path = Path(path)
    doc = Document(str(path))
    raw: list[dict[str, Any]] = []
    tables = 0
    max_cols = 0
    table_cells = 0
    dup_chars = 0
    total_chars = 0
    images = 0
    omml = 0

    for block in iter_block_items(doc):
        if isinstance(block, Paragraph):
            txt = block.text.strip()
            imgs = _para_images(block, doc.part)
            images += len(imgs)
            if block._p.findall(".//" + qn("m:oMath")):
                omml += 1
            if not txt and not imgs:
                continue
            # Word soft line breaks inside one paragraph are real line
            # boundaries in the printed paper (Physics: section header and
            # question 1 share one paragraph).
            chunks = [c.strip() for c in re.split(r"[\n\r\u000b]+", txt) if c.strip()]
            if not chunks:
                chunks = [""]
            for k, chunk in enumerate(chunks):
                raw.append({"text": chunk, "images": imgs if k == 0 else [],
                            "kind": "text"})
                total_chars += len(chunk)
            images_used = len(imgs)
            if images_used and not chunks:
                raw.append({"text": "", "images": imgs, "kind": "text"})
        else:
            tables += 1
            max_cols = max(max_cols, len(block.columns))
            rows = _table_lines(block)
            for txt, _imgs in rows:
                raw.append({"text": txt, "images": [], "kind": "table"})
                total_chars += len(txt)
                table_cells += 1
                cells = txt.split(" | ")
                if len(cells) > 1:
                    uniq = len(set(cells))
                    dup_chars += len(txt) - sum(len(c) for c in set(cells))
    dup_ratio = dup_chars / total_chars if total_chars else 0.0
    avg_len = total_chars / len(raw) if raw else 0.0
    degraded = (
        max_cols > 8
        or tables > 25
        or dup_ratio > 0.18
        or (tables >= 5 and avg_len < 18)
    )
    lines: list[Line] = []
    for i, rec in enumerate(raw, 1):
        text = re.sub(r"[\t\n\r\u3000\u2028\u2029\u000b\u000c]+", " ", rec["text"]).strip()
        if not text and not rec["images"]:
            continue
        lines.append(
            Line(no=len(lines) + 1, text=text, page=None,
                 kind=rec["kind"], images=rec["images"], source="docx")
        )
    return {
        "lines": lines,
        "stats": {
            "paragraphs": sum(1 for r in raw if r["kind"] == "text"),
            "tables": tables,
            "table_rows": table_cells,
            "max_cols": max_cols,
            "dup_ratio": round(dup_ratio, 3),
            "avg_len": round(avg_len, 1),
            "images": images,
            "omml": omml,
            "total_chars": total_chars,
        },
        "degraded": degraded,
        "warnings": [],
    }


_PAGE_NO = re.compile(r"^\s*(?:第\s*)?\d{1,3}\s*(?:页)?(?:\s*/\s*\d{1,3})?\s*$")


def pdf_lines(path: str | Path) -> dict[str, Any]:
    import pymupdf

    path = Path(path)
    doc = pymupdf.open(str(path))
    pages: list[list[str]] = []
    for pno in range(doc.page_count):
        text = doc[pno].get_text("text")
        pages.append(text.splitlines())

    # repeated short lines (headers/footers) — remove if on >= 60% of pages
    if len(pages) >= 4:
        counts: dict[str, int] = {}
        for pl in pages:
            for s in {x.strip() for x in pl if x.strip()}:
                counts[s] = counts.get(s, 0) + 1
        threshold = max(3, int(len(pages) * 0.6))
        repeated = {s for s, c in counts.items() if c >= threshold and len(s) <= 50}
    else:
        repeated = set()

    lines: list[Line] = []
    for pno, pl in enumerate(pages, 1):
        for raw in pl:
            text = re.sub(r"[\t\n\r\u3000\u2028\u2029\u000b\u000c]+", " ", raw).strip()
            if not text:
                continue
            if _PAGE_NO.match(text) or text in repeated:
                continue
            lines.append(Line(no=len(lines) + 1, text=text, page=pno,
                              source="pdf", raw=raw))
    text_pages = sum(1 for pl in pages if sum(len(x.strip()) for x in pl) > 80)
    kind = "text" if text_pages >= max(1, int(len(pages) * 0.8)) else (
        "scanned" if text_pages == 0 else "mixed"
    )
    return {
        "lines": lines,
        "pages": doc.page_count,
        "kind": kind,
        "warnings": [],
        "source_format": "pdf",
        "source_image": None,
    }


def _image_ocr_text(path: Path, ocr_text: str | None = None,
                    ocr_markdown: str | Path | None = None) -> tuple[str, str]:
    """Resolve OCR text for a native image page without inventing content.

    The image remains the source truth.  OCR Markdown is accepted only from an
    explicit caller argument, an explicit ``PREPROCESSING_IMAGE_OCR_DIR``
    mirror, or a same-name ``.ocr.md`` / ``.ocr.txt`` sidecar.  No paid OCR
    call is made implicitly here.
    """
    if ocr_text is not None:
        return ocr_text, "explicit"
    if ocr_markdown is not None:
        p = Path(ocr_markdown)
        return p.read_text(encoding="utf-8"), str(p)
    candidates: list[Path] = []
    for suffix in (".ocr.md", ".ocr.txt", ".md", ".txt"):
        candidates.append(path.with_name(path.name + suffix))
    env_dir = os.environ.get("PREPROCESSING_IMAGE_OCR_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir) / path.with_suffix(".md").name)
        candidates.append(Path(env_dir) / f"{path.stem}.md")
    for candidate in candidates:
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate.read_text(encoding="utf-8"), str(candidate)
    raise ValueError(
        f"image source requires OCR Markdown evidence ({path.name}); "
        "provide ocr_text/ocr_markdown or a .ocr.md sidecar"
    )


def image_lines(path: str | Path, *, ocr_text: str | None = None,
                ocr_markdown: str | Path | None = None) -> dict[str, Any]:
    """Load a native image page through its OCR text evidence.

    The source image itself is never replaced or converted to PDF.  Its path,
    format and (when available) dimensions are retained in the returned
    evidence; line numbers refer to the OCR text plane, not invented layout.
    """
    from PIL import Image

    path = Path(path)
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError(f"unsupported image format: {path.suffix}")
    text, evidence_path = _image_ocr_text(path, ocr_text, ocr_markdown)
    lines: list[Line] = []
    for raw in text.splitlines():
        clean = re.sub(r"[\t\n\r\u3000\u2028\u2029\u000b\u000c]+", " ", raw).strip()
        if clean:
            lines.append(Line(no=len(lines) + 1, text=clean, page=1,
                              source="image", raw=raw))
    dims = None
    try:
        with Image.open(path) as im:
            dims = [int(im.width), int(im.height)]
    except Exception:
        dims = None
    return {
        "lines": lines,
        "pages": 1,
        "kind": "image",
        "warnings": [] if lines else ["empty_ocr_text"],
        "source_format": path.suffix.lower().lstrip("."),
        "source_image": str(path),
        "source_image_dimensions": dims,
        "ocr_evidence_path": evidence_path,
        "stats": {
            "paragraphs": len(lines), "tables": 0, "table_rows": 0,
            "max_cols": 0, "dup_ratio": 0.0, "avg_len": 0.0,
            "images": 1, "omml": 0, "total_chars": sum(len(x.text) for x in lines),
        },
    }


def write_source_text(lines: list[Line], path: str | Path) -> str:
    """Write the canonical line plane (UTF-8, one line per source line).

    Line N in this file == line N in the adapter's MappingContext.lines.
    """
    path = Path(path)
    buf = []
    for ln in lines:
        suffix = ""
        if ln.images:
            suffix = " " + " ".join(f"[[IMG:{x}]]" for x in ln.images)
        buf.append((ln.text or "") + suffix)
    path.write_text("\n".join(buf) + "\n", encoding="utf-8")
    return str(path)


def load(path: str | Path, *, ocr_text: str | None = None,
         ocr_markdown: str | Path | None = None) -> dict[str, Any]:
    """Load PDF, DOCX or a native image source into the canonical line plane.

    DOCX/PDF have native readers.  Images require explicit OCR text evidence
    (see :func:`image_lines`); no silent conversion to PDF is performed.
    Legacy DOC remains supported through the existing converted-DOCX artifact
    path in ``batch.py`` and is not silently parsed as another format.
    """
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".docx":
        data = docx_lines(path)
        data.setdefault("source_format", "docx")
        data.setdefault("source_image", None)
        return data
    if ext == ".pdf":
        return pdf_lines(path)
    if ext in IMAGE_SUFFIXES:
        return image_lines(path, ocr_text=ocr_text, ocr_markdown=ocr_markdown)
    raise ValueError(f"unsupported source format: {ext}")


if __name__ == "__main__":
    import sys

    src = sys.argv[1]
    data = load(src)
    print(json.dumps({
        "stats": data.get("stats"),
        "degraded": data.get("degraded"),
        "pages": data.get("pages"),
        "kind": data.get("kind"),
        "lines": len(data["lines"]),
    }, ensure_ascii=False, indent=2))
