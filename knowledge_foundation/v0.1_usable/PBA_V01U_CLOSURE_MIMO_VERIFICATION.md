# PBA V0.1-usable CLOSURE MIMO 独立复核报告

- 版本对象：`Preprocessing/knowledge_foundation/v0.1_usable/`（USABLE-CLOSURE 后）
- 复核方：MIMO（独立复核，不代执行）
- Owner：Kurt｜执行方：DSH
- 日期：2026-11-30
- 依据任务书：`AITUTORS-KNOWLEDGE-FOUNDATION-V0.1-USABLE-CLOSURE-01`
- 前序：`PBA_V01U_MIMO_VERIFICATION.md` → `CONDITIONAL_PASS`（两阻断）
- **本轮总判：`PASS`（两阻断条件均关闭；可提交 Owner 宣布 `ACCEPTED / FORMAL USABLE BASELINE`）**

---

## 0. 一句话结论

**条件一（课织 9/9 字节一致 + 7,230 节点全绑定）与条件二（数理 705 条全量处置 + 修复后 source_evidence 严格页锚 590/590、真未命中 0）均经 MIMO 独立重算关闭；两处统计对账成立；未发现改标签规避、伪造引文或基线覆盖。**

---

## 1. 条件一：课程结构 — **PASS**

| 检查 | MIMO 独立结果 |
|---|---|
| `curriculum_structure/*.json` 文件数 | **9/9** |
| 与 `v0.1_final/subjects/*/curriculum_structure.json` SHA-256 | **9/9 MATCH**（与 CLOSURE_REPORT 表一致） |
| `audit/curriculum_copy.jsonl` | 9 行，mismatch **0** |
| 正式节点 `structure_id` 可解析 | **7,230 / 7,230** |
| `chapter_name` == 结构 `name`（严格） | **7,230 / 7,230** |
| 九科章节可遍历 | 化21/历38/地27/政24/数18/物25/生25/英5/语20，均 ≥1 |
| README / consumer_contract 指向 `curriculum_structure` | 是；目录非空 |
| manifest 纳入九科课织 hash | 是（与源一致） |

**结论：交付包可独立提供课织，不再依赖回退 `v0.1_final` 读结构 = 条件一关闭。**

---

## 2. 条件二：数理 705 条 — **PASS**

### 2.1 处置台账完整性

| 学科 | 台账行数 | 唯一 relation_id | 与报告 |
|---|---:|---:|---|
| 数学 | **320** | 320 | 一致 |
| 物理 | **385** | 385 | 一致 |
| 合计 | **705** | 705 | 一致 |

处置分布（MIMO 按 `status` 重算）：

| status | 数学 | 物理 | 合计 |
|---|---:|---:|---:|
| source_evidence_kept | 141 | 257 | 398 |
| source_evidence_reanchor | 81 | 86 | 167 |
| source_evidence_repage | 14 | 11 | 25 |
| semantic_derived | 83 | 31 | 114 |
| rejected | 1 | 0 | 1 |
| **合计** | **320** | **385** | **705** |

### 2.2 台账 ↔ 正式层一致性（逐条）

| 检查 | 数学 | 物理 |
|---|---:|---:|
| 台账 status 与正式层 `evidence_level`/去向 **mismatches** | **0** | **0** |
| kept/reanchor/repage 引文严格同页命中 | **141+81+14=236** 全 OK | **257+86+11=354** 全 OK |
| derived 在正式层且为 `semantic_derived` | 83/83 | 31/31 |
| rejected 不在正式层 | 1/1（`kfcr2:268858f37364548d` ∈ auxiliary） | — |
| 台账 `new_page`/`new_quote` 与正式层 | 0 冲突 | 0 冲突 |

### 2.3 修复后 source_evidence 页锚（MIMO 对 OCR `merged.md` 严格去空白）

| 学科 | 正式 source_evidence | 严格同页命中 | 真未命中 | 错页 |
|---|---:|---:|---:|---:|
| 数学 | **236** | **236** | **0** | **0** |
| 物理 | **354** | **354** | **0** | **0** |

与 CLOSURE_REPORT §2.3 一致；**前序阻断（数 ~26% / 物 ~16% 真未命中）已消除。**

### 2.4 未用「批量改标签」规避（硬证据）

- 数学 formal：`total=341 = source 236 + derived 105`（105 = 本轮新 derived 83 + 前序 subject_semantic_map 22）  
- 物理 formal：`total=411 = source 354 + derived 57`（57 = 31 + 前序 26）  
- 关系总数 **5,056 = 5,057 − 1（驳回）**，与报告一致。  
- 全科 `semantic_derived` **298**：`consumer_use` 全部为 **related**（仅关联推荐）；**prerequisite=0**；**reasoning_summary 空=0**。  
- 数理 formal 内 `weak_evidence`/`uncertain`：**0**；weak∩formal：**0**。  
- `prerequisite` 全科 **90**，全部 `source_evidence`（违例 0）。  

**推导样例（有具体理由，非空标签）**：  
- 数 `kfcr2:09387c4a53d24435`：材料未直接写派生，学科上分式不等式化归一元二次成立 → derived。  
- 物 `kfcr2:a981ed86ea3b291c`：同页仅 μ 示例与标题，无 Ff=μFN 直接表述，学科关联明确 → derived。  

**驳回样例**：`kfcr2:268858f37364548d` 扇形面积/弧度公式方向错误 → auxiliary，未进正式层。

**结论：条件二关闭 = 全量有去向 + 页锚真未命中归零 + derived 合规降级而非假 source。**

---

## 3. 统计对账 — **PASS**

| 项 | DSH 旧报 | MIMO 重算 | 裁决 |
|---|---:|---:|---|
| weak_relations | 811 | **808 行 / 808 唯一 ID / dups 0**；∩formal=0 | 以 808 为准，已改报告 |
| 领域成员 / 唯一节点 | 1121 vs 1120 | **memberships 1121 / unique 1120 / dangling 0** | 生物 1 节点跨两域，口径成立 |
| 关系总数 | 5,056 | **5,056** | 一致 |
| source / derived | 4758 / 298 | **4758 / 298** | 一致 |
| 节点 / 内容 / 隔离 | 7230 / 12744 / 3210 | **一致** | PASS |
| 跨章 | 445 | **445** | 一致 |
| manifest 自身 SHA | `56076aee…4598ea` | **`56076aee5556b3dcdc4dc5d4c3e9e4a3597ce306481333c43d92d4a4df4598ea`** | MATCH |

---

## 4. 回归测试与工程 — **PASS**

| 项 | 结果 |
|---|---|
| `quality/usability_tests.json` | **144/144**，fails 0 |
| `quality/closure_tests.json` | **38/38**，fails 0 |
| `quality/validation.json` | `errors=[]`，totals 与重算一致 |
| FINAL_REPORT 口径 | 已改为 **5,056**（不再残留 5057） |

---

## 5. 边界与披露

| 项 | 状态 |
|---|---|
| `v0.1_final` / `v0.1_complete` 未覆盖 | 前序已核；本轮课织为复制源，未改源 |
| 未重跑 OCR / 未写 QCore/DT / 未启 169 V2 | 与任务边界一致 |
| **Git 未 commit** | DSH 已披露：`Preprocessing/.gitignore` L53 `*.jsonl` 忽略数据层；以 **manifest 逐文件 SHA** 固化，manifest 自身 SHA 已复核 MATCH。**不阻断本任务关闭**（任务允许 manifest 固化）；若 Owner 要求 Git 级固化，须另决 `.gitignore`/LFS。 |
| 他科页锚未在本轮全量重做 | 任务限定数理；DSH 已披露通用根因与「不在本次扩张」——**同意，不升为缺陷** |
| 无学科专家 Gold | 沿用前序披露，非本轮条件 |

---

## 6. 分项裁决

| 分项 | 裁决 |
|---|---|
| 条件一：课织交付与绑定 | **PASS** |
| 条件二：数理 705 处置与页锚 | **PASS** |
| 统计对账 808 / 1120 | **PASS** |
| 回归 144+38、工程 0 错 | **PASS** |
| 基线保护与边界 | **PASS** |
| Git 固化策略 | **披露接受**（manifest SHA 固化；Git 策略待 Owner 另裁） |
| **关闭任务总判** | **`PASS`** |

---

## 7. 给 Owner

1. **两个 MIMO 阻断条件已独立复核关闭**；本任务关闭标准 1–10 中，MIMO 侧可确认项均已满足。  
2. **建议 Owner 宣布**：  
   `V0.1-usable = ACCEPTED / FORMAL USABLE BASELINE`  
   （Git 级提交是否补做，由 Owner 就 `.gitignore`/LFS 单独定，不挡知识基线冻结。）  
3. 后续 QCore 题映射 / NLP 图谱 / DT 分析应以本基线 + `consumer_contract.md` 为起点；新知识走增量版本，不重做九科基础建设。  
4. 他科关系页锚若要全量复核，按 DSH 披露单独立项，不在本关闭范围。

---

## 8. MIMO 工作声明

- 独立重算：课织 9/9 hash、7,230 绑定与章名严格一致、705 台账、修复后数理 source 严格页锚、derived/prereq/weak 不变量、两处对账、终态计数、测试与 manifest SHA。  
- 逐条：数学/物理台账 status ↔ 正式层 **0 mismatches**。  
- 未改交付数据；脚本在 `AITutors/_dsh/mimo_verify/`。  

```text
MIMO_VERDICT = PASS
CONDITION_1_CURRICULUM = 9/9 hash-identical; nodes bound 7230/7230; chapter_name strict 7230/7230
CONDITION_2_RELATIONS = 705/705 disposed; math SE 236/236 strict; physics SE 354/354 strict; true_miss=0
REJECTED = 1 (auxiliary, not formal)
DERIVED = 298 all consumer_use=related; prereq_from_derived=0; reasoning_empty=0
RECONCILE = weak 808; domain 1121/1120/0 dang
TESTS = 144/144 + 38/38; validation errors=0
MANIFEST_SHA = 56076aee…4598ea MATCH
GIT = not committed (jsonl gitignore) — disclosed; manifest freeze accepted
```

**停等 Owner 终裁是否宣布 `ACCEPTED / FORMAL USABLE BASELINE`。**  
MIMO 不代 Owner 宣布，不自开下轮。
