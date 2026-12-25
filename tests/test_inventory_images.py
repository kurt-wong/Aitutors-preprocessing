# -*- coding: utf-8 -*-
"""Current-scope images must be discoverable by the exam inventory."""
from __future__ import annotations

from pathlib import Path

from exam_import import inventory


def test_current_scope_image_extensions_are_inventory_kinds() -> None:
    assert {".jpg", ".jpeg", ".png"} <= set(inventory.EXT_KIND)


def test_image_hash_records_real_format(tmp_path: Path) -> None:
    jpg = tmp_path / "sample.jpg"
    jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 8)
    png = tmp_path / "sample.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)

    jpg_rec = inventory.hash_one(("sample.jpg", str(tmp_path)))
    png_rec = inventory.hash_one(("sample.png", str(tmp_path)))

    assert jpg_rec["real_format"] == "jpeg"
    assert jpg_rec["ext_mismatch"] is False
    assert png_rec["real_format"] == "png"
    assert png_rec["ext_mismatch"] is False
