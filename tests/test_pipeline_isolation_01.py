# -*- coding: utf-8 -*-
"""TASK-PREPROC-PIPELINE-ISOLATION-01 针对性验证(零 OCR/VLM API,模拟响应)。

场景表(§五)覆盖:
  01 当前任务正常生成 → 全部引用可解析,交付检查通过(认证闭环)
  02 历史同名 MD(台账无绑定/源已换) → 不得错误复用
  03 历史缺图 MD → 不得认定成功
  04 历史图片目录同名图片 → 不得替代本轮所需图片(下载失败不顶替;
     下载成功则以本轮字节刷新并留痕)
  05 仅远程 URL 的 MD → 不得判定本地交付完成
  06 图片下载失败 → 不产生可被误判为有效的最终产物
  07 半成品/残留重试 → 可安全恢复,无静默错误或错误成功
  08 重试时已有 .incomplete → 不得静默丢失唯一备份
  09 OCR_REPROCESS_INCOMPLETE 开关语义(0/false/no 不触发;1/true/yes 触发)
  10 交付检查通过的产物 → 可被 skip 复用(下游消费证据见任务报告)
"""
import hashlib
import importlib
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "ocr_service"))

import output_manifest as om  # noqa: E402


def _ensure_stub(name, factory):
    if name in sys.modules:
        return
    try:
        spec = importlib.util.find_spec(name)
    except ValueError:
        spec = None
    if spec is None:
        sys.modules[name] = factory()


def _requests_stub():
    req = types.ModuleType("requests")

    class _Session:
        verify = True
        proxies = {}

        def get(self, *a, **k):
            raise RuntimeError("测试禁网")

        def post(self, *a, **k):
            raise RuntimeError("测试禁网")

    req.Session = _Session
    return req


def _urllib3_stub():
    u3 = types.ModuleType("urllib3")

    class _Exceptions:
        class InsecureRequestWarning(Warning):
            pass

    u3.exceptions = _Exceptions
    u3.disable_warnings = lambda *a, **k: None
    return u3


def _stub_optional_deps():
    _ensure_stub("requests", _requests_stub)
    _ensure_stub("urllib3", _urllib3_stub)


JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 60  # 合法 JPEG 魔数 + 填充
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 60


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def make_jsonl(text, images=None):
    rec = {"result": {"layoutParsingResults": [
        {"markdown": {"text": text, "images": images or {}}}]}}
    return json.dumps(rec, ensure_ascii=False)


class FakeResp:
    def __init__(self, status_code=200, content=b"", text="", json_data=None):
        self.status_code = status_code
        self.content = content
        self.text = text
        self._json = json_data

    def json(self):
        return self._json


class FakeNet:
    """process_pdf 全链路假网络:submit → poll → jsonl → 图片下载。"""

    def __init__(self, jsonl_text, img_bytes=None, dl_fail=False, dl_status=200):
        self.jsonl_text = jsonl_text
        self.img_bytes = img_bytes or {}
        self.dl_fail = dl_fail
        self.dl_status = dl_status
        self.posts = []
        self.gets = []
        self.dl_gets = []

    def session_post(self, url, **kw):
        self.posts.append(url)
        return FakeResp(200, json_data={"data": {"jobId": "job-1"}})

    def session_get(self, url, **kw):
        self.gets.append(url)
        return FakeResp(200, json_data={"data": {
            "state": "done",
            "resultUrl": {"jsonUrl": "https://ocr.example/jsonl"}}})

    def safe_get(self, url):
        return FakeResp(200, text=self.jsonl_text)

    def dl_get(self, url, timeout=60):
        self.dl_gets.append(url)
        if self.dl_fail:
            raise RuntimeError("模拟下载中断")
        data = self.img_bytes.get(url, JPEG)
        return FakeResp(self.dl_status, content=data)


@pytest.fixture
def ocr_mod(monkeypatch):
    monkeypatch.setenv("OCR_API_TOKEN", "test-token-not-real")
    _stub_optional_deps()
    mod = importlib.import_module("batch_convert_pdf")
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    return mod


@pytest.fixture
def logs(monkeypatch):
    lines = []

    def _log(msg):
        lines.append(str(msg))

    return lines, _log


def _wire(monkeypatch, mod, net, logs):
    lines, logfn = logs
    monkeypatch.setattr(mod, "log", logfn)
    monkeypatch.setattr(mod, "session",
                        types.SimpleNamespace(post=net.session_post,
                                              get=net.session_get))
    monkeypatch.setattr(mod, "safe_get", net.safe_get)
    monkeypatch.setattr(mod, "_dl_session",
                        types.SimpleNamespace(get=net.dl_get))
    return lines


# ---------------------------------------------------------------------------
# 01 正常生成 → 交付认证闭环
# ---------------------------------------------------------------------------
def test_01_正常生成_交付认证闭环(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    text = '前文\n<img src="imgs/a.jpg">\n后文'
    net = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                  img_bytes={"https://bos/x/a.jpg": JPEG})
    _wire(monkeypatch, ocr_mod, net, logs)

    ok, pages = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert (ok, pages) == (True, 1)

    md = out / "in.md"
    img = out / "imgs" / "a.jpg"
    rep = json.loads((out / "in.imgs_integrity.json").read_text(encoding="utf-8"))
    assert md.is_file() and img.is_file()
    assert img.read_bytes() == JPEG
    assert rep["ok"] is True
    assert rep["md_sha256"] == _sha(md.read_bytes())
    assert any(it.get("sha256") == _sha(JPEG) and it.get("status") == "ok"
               for it in rep["items"])
    assert ocr_mod._existing_delivery_ok(str(md), str(out)) is True
    # 无半成品残留(.part/.tmp)被留在正式路径
    leftovers = [p for p in out.rglob("*") if p.suffix in (".part", ".tmp")]
    assert leftovers == [], leftovers


# ---------------------------------------------------------------------------
# 02 同名产物的身份边界(源已换不得复用;台账无记录保持 R25 既有复用语义)
# ---------------------------------------------------------------------------
def test_02a_同名MD无台账绑定_R25既有复用语义留痕(tmp_path):
    """ISOLATION-01 定案:台账无记录时保持 R25『期望输出存在且>100B→skip』;
    强制复用改由 ①源身份绑定(02b) ②交付契约门(03/04/05) ③下游
    fresh-run 链(x_pdf_papers_v3 不读此路径)共同保证。"""
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    pdf = pdf_root / "A.pdf"
    pdf.write_bytes(b"%PDF-fake-1234")
    out_md = tmp_path / "out" / "A.md"
    out_md.parent.mkdir(parents=True)
    out_md.write_bytes(b"x" * 200)

    skip, reason, _ = om.decide_skip(
        output_md=str(out_md), source_pdf=str(pdf), pdf_root=str(pdf_root),
        output_root=str(tmp_path / "out"), manifest={})
    assert (skip, reason) == (True, "EXISTS")


def test_02b_同名MD但源已换_不复用(tmp_path):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    pdf = pdf_root / "A.pdf"
    pdf.write_bytes(b"%PDF-fake-1234")
    out_md = tmp_path / "out" / "A.md"
    out_md.parent.mkdir(parents=True)
    out_md.write_bytes(b"x" * 200)
    entry = {"source_rel": "A.pdf", "source_size": os.path.getsize(pdf),
             "source_sha256": "0" * 64,  # 与真实字节不符 = 源已换
             "output_rel": "A.md", "written_at": "2026-11-01 00:00:00",
             "pages": 1}

    skip, reason, _ = om.decide_skip(
        output_md=str(out_md), source_pdf=str(pdf), pdf_root=str(pdf_root),
        output_root=str(tmp_path / "out"), manifest={"A.pdf": entry})
    assert (skip, reason) == (False, "SOURCE_CHANGED"), \
        "台账 sha 与当前 source 不符时必须重处理,禁复用同名旧产物"


def test_02c_同名MD且源身份已验真_可复用(tmp_path):
    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    pdf = pdf_root / "A.pdf"
    pdf.write_bytes(b"%PDF-fake-1234")
    out_md = tmp_path / "out" / "A.md"
    out_md.parent.mkdir(parents=True)
    out_md.write_bytes(b"x" * 200)
    entry = {"source_rel": "A.pdf", "source_size": os.path.getsize(pdf),
             "source_sha256": om.file_sha256(str(pdf)),
             "output_rel": "A.md", "written_at": "2026-11-01 00:00:00",
             "pages": 1}

    skip, reason, _ = om.decide_skip(
        output_md=str(out_md), source_pdf=str(pdf), pdf_root=str(pdf_root),
        output_root=str(tmp_path / "out"), manifest={"A.pdf": entry})
    assert (skip, reason) == (True, "EXISTS")


def test_02d_主流程_源身份绑定优先于同名复用(tmp_path, monkeypatch, ocr_mod, logs):
    """main() 集成:台账在册且源已换 → 必须重处理(不得被同名产物短路);
    台账无记录 → 保持 R25 复用语义(不 OCR)。"""
    pdf_root = tmp_path / "maintainess" / "PDF"
    pdf_root.mkdir(parents=True)
    pdf = pdf_root / "A.pdf"
    pdf.write_bytes(b"%PDF-fake-1234")
    out_root = tmp_path / "Ocr-markdown"
    out_dir = out_root / "未分类" / "未分类"
    out_dir.mkdir(parents=True)
    stale_md = out_dir / "A.md"
    stale_md.write_bytes(b"HISTORICAL" * 20)

    monkeypatch.setattr(ocr_mod, "PDF_ROOT", str(pdf_root))
    monkeypatch.setattr(ocr_mod, "OUTPUT_ROOT", str(out_root))
    monkeypatch.setattr(ocr_mod, "LOG_FILE", str(tmp_path / "log.txt"))
    monkeypatch.setattr(ocr_mod, "PAGE_USAGE_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setattr(ocr_mod, "MANIFEST_FILE", str(tmp_path / "manifest.jsonl"))
    calls = []

    def fake_process_pdf(file_path, output_dir, original_filename, page_usage):
        calls.append(original_filename)
        os.makedirs(output_dir, exist_ok=True)
        with open(os.path.join(output_dir, "A.md"), "w", encoding="utf-8") as f:
            f.write("# 新产物\n" + "内容。" * 30 + "\n")
        return True, 3

    monkeypatch.setattr(ocr_mod, "process_pdf", fake_process_pdf)
    lines = _wire(monkeypatch, ocr_mod, FakeNet(""), logs)

    # ① 台账无记录 → R25 复用,不 OCR
    ocr_mod.main()
    assert calls == [], "台账无记录时保持 R25 EXISTS 复用语义"
    assert stale_md.read_bytes() == b"HISTORICAL" * 20

    # ② 台账在册但源已换 → SOURCE_CHANGED 必须重 OCR
    entry = {"source_rel": "A.pdf", "source_size": os.path.getsize(pdf),
             "source_sha256": "0" * 64, "output_rel": "未分类/未分类/A.md",
             "written_at": "2026-11-01 00:00:00", "pages": 1}
    with open(tmp_path / "manifest.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    ocr_mod.main()
    assert calls == ["A.pdf"], "台账源身份与当前 source 不符时必须重处理"
    assert any("SOURCE_CHANGED" in ln for ln in lines), lines


# ---------------------------------------------------------------------------
# 03 历史缺图 MD 不得认定成功
# ---------------------------------------------------------------------------
def test_03_历史缺图MD_不判成功(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    out.mkdir()
    md = out / "in.md"
    text = '<img src="imgs/missing.jpg">' + "x" * 100
    md.write_text(text, encoding="utf-8")
    # 引用实体缺失:无论有无交付凭证都不通过
    assert ocr_mod._existing_delivery_ok(str(md), str(out)) is False
    rep = {"base": "in", "ok": True, "md_sha256": _sha(md.read_bytes()),
           "items": [{"src": "imgs/missing.jpg", "status": "ok",
                      "sha256": _sha(JPEG)}]}
    (out / "in.imgs_integrity.json").write_text(
        json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert ocr_mod._existing_delivery_ok(str(md), str(out)) is False

    # 报告缺席但引用全部合法:向后兼容通过(不破坏既有/22-22 基线产物复用)
    md2 = out / "legacy.md"
    (out / "imgs").mkdir()
    (out / "imgs" / "a.jpg").write_bytes(JPEG)
    md2.write_text('<img src="imgs/a.jpg">' + "x" * 100, encoding="utf-8")
    assert ocr_mod._existing_delivery_ok(str(md2), str(out)) is True


# ---------------------------------------------------------------------------
# 04 历史同名图片不得替代本轮所需图片
# ---------------------------------------------------------------------------
def test_04a_历史同名图片字节不符_不替代(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    out.mkdir()
    md = out / "in.md"
    text = '<img src="imgs/a.jpg">' + "x" * 100
    md.write_text(text, encoding="utf-8")
    (out / "imgs").mkdir()
    (out / "imgs" / "a.jpg").write_bytes(PNG)  # 历史同名图片(内容不同)
    rep = {"base": "in", "ok": True, "md_sha256": _sha(md.read_bytes()),
           "items": [{"src": "imgs/a.jpg", "status": "ok",
                      "sha256": _sha(JPEG)}]}  # 凭证要求的是 JPEG 字节
    (out / "in.imgs_integrity.json").write_text(
        json.dumps(rep, ensure_ascii=False), encoding="utf-8")
    assert ocr_mod._existing_delivery_ok(str(md), str(out)) is False, \
        "历史同名图片字节与交付凭证不符时不得判成功"


def test_04b_下载失败_不以历史图片顶替(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    (out / "imgs").mkdir(parents=True)
    (out / "imgs" / "a.jpg").write_bytes(PNG)  # 历史残留
    text = '<img src="imgs/a.jpg">'
    net = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                  dl_fail=True)
    _wire(monkeypatch, ocr_mod, net, logs)

    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False
    assert not (out / "in.md").exists(), "失败不得留下可被 skip 的最终 md"
    assert (out / "imgs" / "a.jpg").read_bytes() == PNG, \
        "下载失败不得改写历史文件,也不得以其顶替本轮交付"


def test_04c_同名不同字节_碰撞显式失败且不覆盖(tmp_path, monkeypatch, ocr_mod, logs):
    """IMG-DELIVERY-01 既有契约:同 basename 不同内容 => basename_collision
    显式失败,旧文件不得覆盖、不得沿用;人工处置后重试可恢复(见 DSH t_path_guards)。"""
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    (out / "imgs").mkdir(parents=True)
    (out / "imgs" / "a.jpg").write_bytes(PNG)  # 同名不同内容
    text = '<img src="imgs/a.jpg">'
    net = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                  img_bytes={"https://bos/x/a.jpg": JPEG})
    _wire(monkeypatch, ocr_mod, net, logs)

    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False
    assert (out / "imgs" / "a.jpg").read_bytes() == PNG, "旧文件不得被覆盖"
    assert not (out / "in.md").exists(), "失败不得留下可被 skip 的最终 md"
    rep = json.loads((out / "in.imgs_integrity.json").read_text(encoding="utf-8"))
    item = next(it for it in rep["items"] if it.get("src") == "imgs/a.jpg")
    assert item["status"] == "basename_collision"

    # 人工处置(删除冲突文件)后重试可恢复
    (out / "imgs" / "a.jpg").unlink()
    net2 = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                   img_bytes={"https://bos/x/a.jpg": JPEG})
    _wire(monkeypatch, ocr_mod, net2, logs)
    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is True and (out / "imgs" / "a.jpg").read_bytes() == JPEG


# ---------------------------------------------------------------------------
# 05 仅远程 URL 不得判定本地交付完成
# ---------------------------------------------------------------------------
def test_05_仅远程URL_不判完成(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    text = '<img src="https://bos.example/legacy/a.jpg">' + "x" * 100
    net = FakeNet(make_jsonl(text, {"https://bos.example/legacy/a.jpg":
                                    "https://bos.example/legacy/a.jpg"}))
    _wire(monkeypatch, ocr_mod, net, logs)

    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False, "仅远程引用不得视为本地交付完成"
    assert not (out / "in.md").exists()
    inc = out / "in.md.incomplete"
    assert inc.exists(), "失败文本必须以 .incomplete 留证"

    # skip 判定同语义:远程引用在场 = 未通过
    inc.unlink()
    (out / "in.md").write_text(text, encoding="utf-8")
    assert ocr_mod._existing_delivery_ok(str(out / "in.md"), str(out)) is False


# ---------------------------------------------------------------------------
# 06 下载失败不产生可误判的最终产物
# ---------------------------------------------------------------------------
def test_06_下载失败_无最终产物与半成品(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    text = '<img src="imgs/a.jpg">'
    net = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                  dl_status=500)
    _wire(monkeypatch, ocr_mod, net, logs)

    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False
    assert not (out / "in.md").exists()
    assert not (out / "imgs" / "a.jpg").exists(), "下载失败不得留下可误判的实体"
    junk = [p for p in out.rglob("*") if p.suffix in (".part", ".tmp")]
    assert junk == [], junk


# ---------------------------------------------------------------------------
# 07 半成品/残留重试可安全恢复
# ---------------------------------------------------------------------------
def test_07_半成品残留_重试可恢复(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    (out / "imgs").mkdir(parents=True)
    (out / "imgs" / "a.jpg.tmp").write_bytes(b"PARTIAL")  # 上轮中断残留
    (out / "imgs" / "a.jpg.part").write_bytes(b"PARTIAL")
    text = '<img src="imgs/a.jpg">'

    # 第一轮:下载中断
    net1 = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                   dl_fail=True)
    _wire(monkeypatch, ocr_mod, net1, logs)
    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False and not (out / "in.md").exists()

    # 第二轮:重试成功,残留物不得干扰
    net2 = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                   img_bytes={"https://bos/x/a.jpg": JPEG})
    _wire(monkeypatch, ocr_mod, net2, logs)
    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is True
    assert (out / "in.md").exists()
    assert (out / "imgs" / "a.jpg").read_bytes() == JPEG
    assert ocr_mod._existing_delivery_ok(str(out / "in.md"), str(out)) is True


# ---------------------------------------------------------------------------
# 08 .incomplete 备份不得静默丢失
# ---------------------------------------------------------------------------
def test_08_incomplete备份不覆盖(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    out.mkdir()
    pdf = tmp_path / "in.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    old = out / "in.md.incomplete"
    old.write_text("OLD-BACKUP", encoding="utf-8")

    text = '<img src="imgs/nomap.jpg">'  # 未映射 → 交付失败
    net = FakeNet(make_jsonl(text, {}))
    _wire(monkeypatch, ocr_mod, net, logs)
    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "in.pdf", {"used": 0})
    assert ok is False
    assert old.read_text(encoding="utf-8") == "OLD-BACKUP", "旧备份不得被覆盖"
    news = [p for p in out.iterdir()
            if p.name.startswith("in.md.incomplete") and p != old]
    assert len(news) == 1, f"必须产生新的唯一备份,实际: {[p.name for p in out.iterdir()]}"


# ---------------------------------------------------------------------------
# 09 开关语义
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    (None, False), ("", False), ("0", False), ("false", False),
    ("False", False), ("no", False), ("NO", False),
    ("1", True), ("true", True), ("TRUE", True), ("yes", True), ("YES", True),
])
def test_09a_开关真值表(ocr_mod, monkeypatch, logs, value, expected):
    lines, logfn = logs
    monkeypatch.setattr(ocr_mod, "log", logfn)
    if value is None:
        monkeypatch.delenv("OCR_REPROCESS_INCOMPLETE", raising=False)
    else:
        monkeypatch.setenv("OCR_REPROCESS_INCOMPLETE", value)
    assert ocr_mod._env_flag("OCR_REPROCESS_INCOMPLETE") is expected


def test_09b_非法值按假处理并留痕(ocr_mod, monkeypatch, logs):
    lines, logfn = logs
    monkeypatch.setattr(ocr_mod, "log", logfn)
    monkeypatch.setenv("OCR_REPROCESS_INCOMPLETE", "maybe")
    assert ocr_mod._env_flag("OCR_REPROCESS_INCOMPLETE") is False
    assert any("ENV-INVALID" in ln for ln in lines), lines


def test_09c_开关0不触发重处理_1触发(tmp_path, monkeypatch, ocr_mod, logs):
    pdf_root = tmp_path / "maintainess" / "PDF"
    pdf_root.mkdir(parents=True)
    (pdf_root / "A.pdf").write_bytes(b"%PDF-fake-1234")
    out_root = tmp_path / "Ocr-markdown"
    md_dir = out_root / "未分类" / "未分类"
    md_dir.mkdir(parents=True)
    # 缺图产物(有凭证但实体缺失)→ 交付检查不通过
    md = md_dir / "A.md"
    text = '<img src="imgs/missing.jpg">' + "x" * 100
    md.write_text(text, encoding="utf-8")
    rep = {"base": "A", "ok": True, "md_sha256": _sha(md.read_bytes()),
           "items": [{"src": "imgs/missing.jpg", "status": "ok",
                      "sha256": _sha(JPEG)}]}
    (md_dir / "A.imgs_integrity.json").write_text(
        json.dumps(rep, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(ocr_mod, "PDF_ROOT", str(pdf_root))
    monkeypatch.setattr(ocr_mod, "OUTPUT_ROOT", str(out_root))
    monkeypatch.setattr(ocr_mod, "LOG_FILE", str(tmp_path / "log.txt"))
    monkeypatch.setattr(ocr_mod, "PAGE_USAGE_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setattr(ocr_mod, "MANIFEST_FILE", str(tmp_path / "manifest.jsonl"))
    # 台账已绑定本 source(decide_skip → EXISTS skip),开关只管辖
    # "已绑定但交付不通过"的迁移路径;无绑定场景见 test_02d(隔离语义直通重处理)。
    entry = om.make_entry(source_pdf=str(pdf_root / "A.pdf"), pdf_root=str(pdf_root),
                          output_md=str(md), output_root=str(out_root),
                          pages=1, written_at="2026-11-01 00:00:00")
    with open(tmp_path / "manifest.jsonl", "w", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    calls = []

    def fake_process_pdf(file_path, output_dir, original_filename, page_usage):
        calls.append(original_filename)
        return True, 3

    monkeypatch.setattr(ocr_mod, "process_pdf", fake_process_pdf)
    lines = _wire(monkeypatch, ocr_mod, FakeNet(""), logs)

    monkeypatch.setenv("OCR_REPROCESS_INCOMPLETE", "0")
    ocr_mod.main()
    assert calls == [], 'OCR_REPROCESS_INCOMPLETE="0" 不得触发重处理'
    assert any("IMG-INCOMPLETE-BLOCKED" in ln for ln in lines), lines

    calls.clear()
    lines.clear()
    monkeypatch.setenv("OCR_REPROCESS_INCOMPLETE", "1")
    ocr_mod.main()
    assert calls == ["A.pdf"], 'OCR_REPROCESS_INCOMPLETE="1" 必须触发迁移重处理'
    assert any("IMG-MIGRATE" in ln for ln in lines), lines


# ---------------------------------------------------------------------------
# 10 通过交付检查的产物可被复用(skip),不再触发 OCR
# ---------------------------------------------------------------------------
def test_10_认证产物_可复用跳过(tmp_path, monkeypatch, ocr_mod, logs):
    out = tmp_path / "out"
    pdf = tmp_path / "A.pdf"
    pdf.write_bytes(b"%PDF-fake-1234")
    text = '<img src="imgs/a.jpg">' + "x" * 100
    net = FakeNet(make_jsonl(text, {"imgs/a.jpg": "https://bos/x/a.jpg"}),
                  img_bytes={"https://bos/x/a.jpg": JPEG})
    _wire(monkeypatch, ocr_mod, net, logs)
    ok, _ = ocr_mod.process_pdf(str(pdf), str(out), "A.pdf", {"used": 0})
    assert ok is True
    assert ocr_mod._existing_delivery_ok(str(out / "A.md"), str(out)) is True

    pdf_root = tmp_path / "pdfs"
    pdf_root.mkdir()
    (pdf_root / "A.pdf").write_bytes(pdf.read_bytes())
    entry = om.make_entry(source_pdf=str(pdf_root / "A.pdf"), pdf_root=str(pdf_root),
                          output_md=str(out / "A.md"), output_root=str(out),
                          pages=1, written_at="2026-11-01 00:00:00")
    skip, reason, _ = om.decide_skip(
        output_md=str(out / "A.md"), source_pdf=str(pdf_root / "A.pdf"),
        pdf_root=str(pdf_root), output_root=str(out),
        manifest={entry["source_rel"]: entry})
    assert (skip, reason) == (True, "EXISTS"), "认证产物 + 源身份已验真 → 可复用"


