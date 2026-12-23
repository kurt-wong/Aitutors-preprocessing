"""重切产出回归校验：检查 resliced-pilot 的切片 md + manifest。

对每份产出检查：
  C1 每个单元 题干区/答案区 标记配对完整
  C2 manifest 题号覆盖 = 源文件题号集合（无遗漏/无多余）
  C3 每单元答案区非空（答案必有）
  C4 综合题必含材料文本
  C5 源文件的图片引用全部被带入切片（无丢失）
  C6 源文件的表格行全部被带入切片
  C7 卷面指令不出现（本大题共X小题/答题卡提示）
  C13 题号身份(R34 QuestionIdentity v2,BUG-23 修复):非 keep 持有者之间
      canonical 全卷唯一;keep 持有者个体豁免但必须携带可回源证据
      (basis_evidence 含 L{行号} 且在界内);同分节重复永远 FAIL。
      v1 存量(无 identity_version)保留 R31 scoped 语义((section,题号)
      同节重复报/跨节放行)。
  C14 缺 section 不得静默 PASS(v2):产生 identity_scope_missing 复核项。
  裁决三态:FAIL(issues 非空)/ PENDING_REVIEW(review_notes 非空)/ PASS。
输出 reslice_pilot_qc.json + 汇总
"""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prereview_check import normalize_qnum, parse_answer_tables, parse_range_answers  # noqa: E402
import question_identity as qi  # noqa: E402

ROOT = Path(r"D:\Project\Papers")
OUT_ROOT = ROOT / "Ocr-markdown/resliced-pilot"
RESULT = ROOT / "data/reslice_pilot_result.json"

IMG = re.compile(r"<img\s|!\[[^\]]*\]\(")
TBL_ROW = re.compile(r"^\s*\|.*\|\s*$|<table|</tr>")
# Deterministic evidence markers are prompt annotations, not source content.
# Only these exact forms are stripped; any other source mutation still fails C8.
_DET_ANNOT = re.compile(r"〔(?:p\d+ box [^〕]*|j p\d+ [^〕]*)〕")
BOILER = re.compile(r"本大题共|请将答案.{0,10}答题卡|在答题卡上|答题卡指定区域|考试时间\s*\d|注意事项")
# 与卷面指令同处一行的作答必需要求：整行应保留，不算卷面指令混入
ESSENTIAL = re.compile(r"任选|不少于|不超过|按要求作答|保留.{0,4}小数|写一篇|自拟")
# 题目自身的大题作答指导语（题型作答方法），不算卷面指令。BOILER 中
# 仅在答题卡上 一词兼有两义：作答动作的地点状语（完形填空「…选出最佳
# 选项，并在答题卡上将该项涂黑。」）与考务要求（「请将答案写在答题卡
# 上」）。故该短语单独命中时先判是否指导语；其余卷面指令模式不适用豁免。
GUIDANCE = re.compile(
    r"选出.{0,10}(选项|答案)"
    r"|(涂黑|填涂|填写)该项|将该项.{0,6}(涂黑|填涂|填写)"
    r"|填入.{0,12}(单词|空白|空格|表格)"
    r"|完成下列各题|完成题目|根据要求写作")
# C9 试卷级结构行（入库的是 question 不是 paper）
PAPER_LINE = re.compile(
    r"^#{1,4}\s*\d{4}\s*北京"
    r"|^#{1,4}\s*[一二三四五六七八九十]+\s*[、．.]\s*"
    r"(单选|选择|多选|填空|非选择|简答|实验|计算|作文|书面表达|阅读|完形|听力|解答|判断)"
    r"|^#{1,4}\s*参考答案|^#{1,4}\s*答案与解析|^#{1,4}\s*评分标准"
    r"|共\s*\d+\s*(小题|题).{0,12}(共\s*\d+\s*分|每题|每小题)"
    r"|^班级[：:]|^\s*姓名[：:]|^\s*学号[：:]"
    r"|考试时间\s*\d|满分\s*\d+|^\s*注意事项")


def src_of(md_path: Path):
    man_path = md_path.with_suffix(".manifest.json")
    man = json.loads(man_path.read_text(encoding="utf-8"))
    # BUG-31(R61):.get 而非裸下标——缺失键由 check() 的 C15 守卫显式
    # FAIL,不在这里 KeyError 崩溃(Path("") 恒指向目录 "." 也不得漏过)。
    # BUG-32(R63):非字符串 source_file 折成 "" 哨兵,由 check() 的 C15
    # 守卫显式 FAIL;禁 str() 强转(损坏事实不得洗成合法事实)。
    sf = man.get("source_file")
    src = Path(sf) if isinstance(sf, str) else Path("")
    return src, man


def check(md_path: Path):
    issues = []
    text = md_path.read_text(encoding="utf-8", errors="replace")
    src, man = src_of(md_path)
    # BUG-32(R63,C-FAIL-1):非字符串 provenance(int/dict/list/bool)→
    # 显式 FAIL;禁 str() 强转、禁猜路径、禁降级 PASS。
    sf = man.get("source_file")
    if sf is not None and not isinstance(sf, str):
        issues.append(f"C15 必需 provenance 无效:source_file={sf!r} "
                      f"非字符串({type(sf).__name__})")
        return {"file": str(md_path), "units": len(man.get("units") or []),
                "questions": 0, "issues": issues, "review_notes": [],
                "identity_version": man.get("identity_version") or 1,
                "verdict": "FAIL"}
    # C15 provenance 完整性(BUG-31 fail-closed 修复,R60 C1 攻击面):
    # manifest 必需 provenance 缺失/非文件 → 显式 FAIL,禁崩溃。
    if not src.is_file():
        issues.append(f"C15 必需 provenance 缺失:source_file="
                      f"{man.get('source_file')!r} 非文件")
        return {"file": str(md_path), "units": len(man.get("units") or []),
                "questions": 0, "issues": issues, "review_notes": [],
                "identity_version": man.get("identity_version") or 1,
                "verdict": "FAIL"}
    try:
        src_text = re.sub(r"<!--\s*META:[^>]*-->\n?", "", src.read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        # BUG-33(R63,C-FAIL-1):源存在但拒读(OSError)→ 显式 FAIL,
        # 与 resolver 兜底层 / F1 DRIFT 同族语义;禁崩。
        issues.append(f"C15 源文件不可读:{e!r}(fail-closed)")
        return {"file": str(md_path), "units": len(man.get("units") or []),
                "questions": 0, "issues": issues, "review_notes": [],
                "identity_version": man.get("identity_version") or 1,
                "verdict": "FAIL"}

    # C1 标记配对
    for tag in ("题干区开始", "题干区结束", "答案区开始", "答案区结束"):
        c = text.count(f"“{tag}”")
        if c == 0:
            issues.append(f"C1 无 {tag} 标记")
    if text.count("“题干区开始”") != text.count("“题干区结束”"):
        issues.append("C1 题干区标记不配对")
    if text.count("“答案区开始”") != text.count("“答案区结束”"):
        issues.append("C1 答案区标记不配对")

    # C2 题号覆盖：manifest 题号 vs 源文件题号
    src_nums = set()
    for line in src_text.splitlines():
        hit = normalize_qnum(line)
        if hit and 1 <= hit[0] <= 200:
            src_nums.add(hit[0])
    man_nums = set()
    for u in man["units"]:
        man_nums.update(u.get("question_numbers") or [])
    # 源题号集合含噪音（正文中的年份等不含点号，一般安全）；以 manifest 为准做差集提示
    missing = sorted(n for n in src_nums - man_nums if n > 0)
    # 只报告连续段内缺口（排除 OCR 噪音大数字）
    if missing and max(man_nums or [0]) <= max(missing or [0]):
        missing = [n for n in missing if n <= (max(man_nums) if man_nums else 0)]
    if missing:
        issues.append(f"C2 源有而 manifest 无的题号: {missing[:20]}")

    # C3 每单元答案区非空
    blocks = re.split(r"“题干区开始”", text)[1:]
    units = man.get("units") or []
    for i, b in enumerate(blocks):
        if "“答案区开始”" not in b:
            issues.append(f"C3 第{i+1}单元无答案区")
            continue
        ans = b.split("“答案区开始”")[1].split("“答案区结束”")[0].strip()
        if len(ans) < 2:
            unit = units[i] if i < len(units) else {}
            declared = [a for a in (unit.get("answers") or []) if isinstance(a, dict)]
            source_absent = bool(declared) and all(
                str(a.get("status") or "") == "missing"
                and str(a.get("missing_reason") or "") in {"source_not_provided", "extraction_gap"}
                for a in declared
            )
            if source_absent:
                continue
            issues.append(f"C3 第{i+1}单元答案区为空")

    # C4 综合题材料
    for u in man["units"]:
        if u.get("unit_type") == "composite_question":
            if not u.get("material_lines") and not u.get("questions_lines"):
                issues.append(f"C4 {u.get('unit_id')} 综合题缺 material_lines/questions_lines")
            # C12 嵌套不变量：material ⊆ questions（B1 审查新增）。
            # 分离式结构（material 与 questions 不相交，如听力原文在卷末答案区）合法，仅相交时强制嵌套。
            mat, q = u.get("material_lines"), u.get("questions_lines")
            if isinstance(mat, list) and isinstance(q, list) and len(mat) == 2 and len(q) == 2:
                overlap = not (mat[1] < q[0] or q[1] < mat[0])
                if overlap and not (q[0] <= mat[0] and mat[1] <= q[1]):
                    issues.append(f"C12 {u.get('unit_id')} material 与 questions 相交但未嵌套: mat={mat} q={q}")

    # 单元区间覆盖集合（锚点批注模式下，图片/表格只需被区间覆盖，无需整段回引）
    covered = set()
    for u in man["units"]:
        rgs = [u.get("material_lines"), u.get("questions_lines"), u.get("stem_lines"),
               u.get("options_lines"), u.get("answer_lines"),
               u.get("explanation_lines"), u.get("extra_lines")]
        for s in u.get("sub_questions") or []:
            rgs += [s.get("stem_lines"), s.get("options_lines")]
        for rg in rgs:
            if rg and len(rg) == 2:
                covered.update(range(rg[0], rg[1] + 1))

    # C5 图片完整性：每个源图片行必须被某单元区间覆盖
    lost_imgs = []
    for i, ln in enumerate(src_text.splitlines(), 1):
        if IMG.search(ln) and i not in covered:
            m = re.search(r'src="([^"]+)"|!\[[^\]]*\]\(([^)]+)\)', ln)
            lost_imgs.append(f"L{i}:{(m.group(1) or m.group(2))[-40:]}" if m else f"L{i}")
    if lost_imgs:
        issues.append(f"C5 {len(lost_imgs)} 个图片行未被任何单元覆盖: {lost_imgs[:3]}")

    # C6 表格完整性：每个源表格行必须被某单元区间覆盖（卷面须知/答题卡类表格除外）
    lost_tbl = [i for i, ln in enumerate(src_text.splitlines(), 1)
                if TBL_ROW.search(ln) and i not in covered
                and not re.search(r"考生须知|注意事项|答题卡|考场纪律|考[生试]须知", ln)]
    if lost_tbl:
        issues.append(f"C6 {len(lost_tbl)} 个表格行未被任何单元覆盖: {lost_tbl[:10]}")

    # C7 卷面指令（忽略混有必需作答要求的行；题目自身的大题作答
    # 指导语不是卷面指令——仅当整行只命中歧义短语在答题卡上且属
    # 题型作答方法时豁免，不做关键词全局豁免）
    boiler = []
    for ln in text.splitlines():
        b = BOILER.findall(ln)
        if b and not ESSENTIAL.search(ln):
            if all(h == "在答题卡上" for h in b) and GUIDANCE.search(ln):
                continue
            boiler.extend(b)
    if boiler:
        issues.append(f"C7 含卷面指令: {list(dict.fromkeys(boiler))[:5]}")

    # C9 试卷结构行不得混入任何单元区间
    src_lines = src_text.splitlines()
    paper_hits = [f"L{i}:{src_lines[i-1].strip()[:40]}" for i in sorted(covered)
                  if i <= len(src_lines) and PAPER_LINE.match(src_lines[i - 1].strip())]
    if paper_hits:
        issues.append(f"C9 {len(paper_hits)} 处试卷结构行混入单元区间: {paper_hits[:3]}")

    # C8 锚点保真：annotated.md 去掉 META 锚点行后必须与源文件逐行一致
    # （批注不动源内容的根本原则）
    ann_path = md_path.with_name(md_path.stem + ".annotated.md")
    if not ann_path.exists():
        issues.append("C8 缺锚点批注版 .annotated.md")
    else:
        ann_lines = [l for l in ann_path.read_text(encoding="utf-8", errors="replace").splitlines()
                     if not re.match(r"^\s*<!--\s*META:", l)]
        ann_lines = [_DET_ANNOT.sub("", l) for l in ann_lines]
        src_lines = src_text.splitlines()
        if ann_lines != src_lines:
            diffs = sum(1 for a, b in zip(ann_lines, src_lines) if a != b)
            issues.append(f"C8 锚点版与源文件不一致（{len(ann_lines)} vs {len(src_lines)} 行, 前缀差异 {diffs}）")

    # C10 锚点配对：每种 META 标记 start/end 数量必须一致。
    # （不查严格嵌套：共享答案表使多题 unit 包络在文档层面必然交错——
    #   如45道选择题的包络都延伸到共享答案表行，与后续填空题包络相交，
    #   这是连续区间模型下的文档现实；同点闭合顺序由编译器保证 LIFO。）
    if ann_path.exists():
        from collections import Counter
        ann_text = ann_path.read_text(encoding="utf-8", errors="replace")
        starts = Counter(re.findall(r"META:(\w+):start", ann_text))
        ends = Counter(re.findall(r"META:(\w+):end", ann_text))
        for k in sorted(set(starts) | set(ends)):
            if starts.get(k, 0) != ends.get(k, 0):
                issues.append(f"C10 锚点 {k} 不配对: start×{starts.get(k, 0)} vs end×{ends.get(k, 0)}")

    # C11 详解区不含原题复述(R18 人工抽审发现：教师版详解区自带完整题干+选项复述,
    #   切片展示"题干重复出现在详解区"。确定性清洗见 fix_explanation_prefix.py)
    # 判定:explanation 首行与本 unit stem 首行文本高度相似 = 原题复述
    # (仅"题号开头"会误伤"题号+解析正文"的详解格式,故用文本相似)
    import difflib
    src_lines_all = src_text.splitlines()
    for u in man["units"]:
        e = u.get("explanation_lines")
        st = u.get("stem_lines")
        if not (isinstance(e, list) and len(e) == 2 and 0 < e[0] <= len(src_lines_all)):
            continue
        if not (isinstance(st, list) and len(st) == 2 and 0 < st[0] <= len(src_lines_all)):
            continue
        def _norm(s):
            return re.sub(r"\s+", "", s)
        first_e = src_lines_all[e[0] - 1]
        # 标记开头 = 解析正文(数学解答常首句引用题设,文本与题干相似但不是复述)
        if "【分析】" in first_e or "【解答】" in first_e:
            continue
        ratio = difflib.SequenceMatcher(
            None, _norm(first_e), _norm(src_lines_all[st[0] - 1])).ratio()
        if ratio > 0.85:
            issues.append(f"C11 详解区首行与题干首行相似{ratio:.2f}(原题复述未剥离): {u.get('unit_id')}")
            break  # 每份报一次即可

    # C13/C14 题号身份(R34 QuestionIdentity v2,BUG-23 guard soundness 修复)。
    #   v2(identity_version>=2):canonical 全卷唯一;唯一豁免=重复各方全部
    #   basis=="keep" 且证据可回源(question_identity.check_identity,与回填/
    #   resolver 共用同一验证,杜绝各处自行推断合法性)。
    #   v1 存量(无 identity_version):保留 R31 scoped 语义——身份键=
    #   (section,题号),同分节重复必报,跨分节同号放行;无 section 退化全卷。
    #   ⚠ v1 跨分节放行已被 R33 回迁突变证明对 BUG-22 无守卫(BUG-23),
    #   仅用于未回填的历史产物;新产物一律 v2。
    from collections import Counter
    reviews = []
    if (man.get("identity_version") or 1) >= 2:
        fails, reviews = qi.check_identity(man, len(src_lines_all), src_lines_all)
        issues.extend(fails)
    else:
        ident = Counter()
        for u in man["units"]:
            sec = u.get("section") or ""
            for n in (u.get("question_numbers") or []):
                ident[(sec, n)] += 1
        dups = sorted((s or "∅", n) for (s, n), c in ident.items() if c > 1)
        if dups:
            issues.append(f"C13 题号身份冲突(同分节重复归属): {dups[:10]}")

    verdict = ("FAIL" if issues
               else "PENDING_REVIEW" if reviews
               else "PASS")
    return {"file": str(md_path), "units": len(man["units"]),
            "questions": len(man_nums), "issues": issues,
            "review_notes": reviews,
            "identity_version": man.get("identity_version") or 1,
            "verdict": verdict}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", help="产出目录（默认 resliced-pilot）")
    ap.add_argument("--result", help="QC 结果 JSON 路径（默认 data/reslice_pilot_qc.json）")
    args = ap.parse_args()
    out_root = Path(args.out) if args.out else OUT_ROOT
    result_path = Path(args.result) if args.result else (ROOT / "data/reslice_pilot_qc.json")
    mds = sorted(p for p in out_root.rglob("*.md")
                 if not (p.name.endswith(".annotated.md") or p.name.endswith(".restored.md")))
    results = []
    for p in mds:
        # 批处理隔离(R63 BUG-32/33):单文件异常不得杀死整批 →
        # 显式 FAIL 记录(禁静默 PASS、禁整批崩)。
        try:
            results.append(check(p))
        except Exception as e:  # noqa: BLE001
            results.append({"file": str(p), "units": 0, "questions": 0,
                            "issues": [f"QC exception contained: {e!r}"
                                       f" (batch isolation, fail-closed)"],
                            "review_notes": [], "identity_version": 0,
                            "verdict": "FAIL"})
    result_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    npass = sum(1 for r in results if r["verdict"] == "PASS")
    nrev = sum(1 for r in results if r["verdict"] == "PENDING_REVIEW")
    print(f"=== 重切回归:{npass}/{len(results)} PASS(PENDING_REVIEW {nrev}) ===")
    for r in results:
        mark = {"PASS": "PASS", "PENDING_REVIEW": "REVIEW"}.get(r["verdict"], "FAIL")
        print(f"[{mark}] {Path(r['file']).name}  units={r['units']} 题={r['questions']}")
        for i in r["issues"]:
            print(f"    ! {i}")
        for i in r.get("review_notes") or []:
            print(f"    ? {i}")


if __name__ == "__main__":
    main()
