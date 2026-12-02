# V0.1-usable 条件关闭报告（MIMO CONDITIONAL_PASS → 关闭）

- 版本：`V0.1-usable`
- 本轮任务：`AITUTORS-KNOWLEDGE-FOUNDATION-V0.1-USABLE-CLOSURE-01`
- 执行：DSH；独立复核：MIMO（待复）
- 日期：2026-11-30
- 状态：**DSH 侧两个阻断条件已关闭；等待 MIMO 复核后由 Owner 宣布 `ACCEPTED / FORMAL USABLE BASELINE`**

---

## 1. 条件一：课程结构交付（已关闭）

从 `v0.1_final/subjects/*/curriculum_structure.json` 逐字节复制到 `v0.1_usable/curriculum_structure/`，九科全部到位，源/目标 SHA-256 一致。

| 学科 | 字节 | SHA-256 |
|---|---:|---|
| 化学 | 83,488 | `bb43c16ef1ca6f7b4c26319b3774e43c9e90ec7a3a7451f12079d1607b15f356` |
| 历史 | 135,630 | `749dc56701387a5f7d5dd73aa86f3211e642ad930e22dc930344a29745b6c9d0` |
| 地理 | 128,068 | `1c5594cb5d741559a18c18891717369dbf748303b7f0fe75c43b2e8952752846` |
| 思想政治 | 89,409 | `57e48e43ba7853539b10f52f6dd91704f6468f5f35289d9f81799ee424469a42` |
| 数学 | 119,430 | `1c0eaecee47c53d78fa0b20211dacf158d0db0d5e95265be81b52ee2d1c27db6` |
| 物理 | 72,211 | `25a891a255e06739f61be33890336b9aef7539282864a1cfa4d60031c72b0346` |
| 生物 | 93,709 | `633f857db921fe7c94ccc499d2c709d335b18afa4486176bc0c429e60bd227c0` |
| 英语 | 102,452 | `56643048d5af207841250f2690c17908cda20343151316aaede33d3008b08c4b` |
| 语文 | 97,288 | `c4f056b539cf978b2ec61de7794e8785c94d75352ab4385dd00eab2cf8d51fef` |

审计：`audit/curriculum_copy.jsonl`（源路径/目标路径/字节/SHA-256/一致性）。

独立读取验证：

- 九科结构文件全部可加载；
- 九科章节可遍历（每科 ≥1 章）；
- 7,230 个正式节点的 `structure_id` 全部可解析，`chapter_name` 与结构名称 100% 一致；
- 不需要回退 `v0.1_final`。

对应测试：`quality/closure_tests.json` 中 `curriculum_files`、`curriculum_hash/*`、`structure_load/*`、`all_nodes_bound_to_chapter`、`chapter_name_consistent`。

---

## 2. 条件二：数学、物理 source_evidence 页锚（已关闭）

### 2.1 全量处置结果

| 学科 | 原 source_evidence | 保留 | 重锚引文 | 重锚页 | 转 semantic_derived | 驳回 | 修复后 source_evidence |
|---|---:|---:|---:|---:|---:|---:|---:|
| 数学 | 320 | 141 | 81 | 14 | 83 | 1 | 236 |
| 物理 | 385 | 257 | 86 | 11 | 31 | 0 | 354 |
| **合计** | **705** | **398** | **167** | **25** | **114** | **1** | **590** |

- 修复后正式层 `source_evidence`：数学 236、物理 354；对 OCR 页文本做**严格（去空白）同页校验，命中 100%**。
- 真未命中：**0**；错页：**0**；部分命中：**0**（正式层）。
- 1 条驳回（数学 `kfcr2:268858f37364548d`）：关系方向错误（弧度制扇形面积公式与弧度数公式的推导方向反了），已移入 `auxiliary/rejected_relations_mathematics.jsonl`，未保留为正式关系。
- 处置台账：`quality/relation_dispositions_math*.jsonl`、`quality/relation_dispositions_physics*.jsonl`；逐条含原页、新页/新引文或推导理由。

### 2.2 修复方式（不是只改标签）

1. **页偏移**：引文在相邻页精确命中 → 修正 `page`，并用该页连续原文重写引文。例：数学 `kfcr2:75c48c8280e8356d` 132→131；物理 `kfcr2:87450765c6f3636b` 52→53。
2. **引文截断/拼接**：同页宽松命中 → 在页内重新锚定连续原文片段，替换原引文。例：数学 `kfcr2:7a63b47e6af26dd2`、物理 `kfcr2:46a7f914564a4628`。
3. **材料无直接证据但关系成立**：转 `semantic_derived`，清空 `evidence_refs`，写入真实推导理由，限制为关联推荐；推导型前置改 `depends_on`。例：数学 `kfcr2:09387c4a53d24435`（分式不等式解法与一元二次不等式）；物理 `kfcr2:a981ed86ea3b291c`（动摩擦因数与滑动摩擦力）。
4. **关系不成立**：驳回并移入 auxiliary，不保留数量。例：上述方向错误关系。
5. **无法可靠定位**：无。所有 705 条均有明确去向。

### 2.3 页锚验收（独立复算）

| 学科 | 修复后 source_evidence | 严格同页 | 宽松同页 | 错页 | 部分 | 真未命中 |
|---|---:|---:|---:|---:|---:|---:|
| 数学 | 236 | 236 | 0 | 0 | 0 | **0** |
| 物理 | 354 | 354 | 0 | 0 | 0 | **0** |

复算脚本：`build/closure/rel_stats.py`；输出：`work/closure/mathematics_anchor_stats.json`、`physics_anchor_stats.json`。

### 2.4 通用性检查

页锚问题源于旧产线“关系引文由章节模型生成、未逐条回页校验”，不是数学/物理独有。但本轮按任务边界只对数理执行全量修复；其他七科已在 V0.1-usable 前序轮做过来源证据核验与 weak 隔离，本轮未借机重构。若后续要九科全量页锚复核，应单独立项，不在本次条件关闭内扩张。

---

## 3. 统计差异对账

### 3.1 weak_relations：报告 811 → 实际 808

- `auxiliary/weak_relations.jsonl`：**808 行，808 个唯一 relation_id，0 重复**。
- 811 来自 V0.1-complete 的 `weak_evidence_relations` 统计；V0.1-usable 组装时已因端点/去重减少到 808，最终报告误用了旧数。
- 已修正 `FINAL_REPORT.md` 与 `quality/summary.json` 口径：**808**。

### 3.2 领域覆盖节点：1,121 vs 1,120

- 53 个领域的 `node_ids` 合计 **1,121 条成员关系**；
- 去重后 **1,120 个唯一节点**（生物有 1 个节点同时属于两个领域）；
- 悬空 ID **0**。
- 覆盖率 1,120 / 7,230 = 15.5%。未增加任何无依据领域映射。

对账文件：`quality/reconciliation.json`。

---

## 4. 回归测试

| 测试 | 结果 |
|---|---|
| 原有下游消费测试 | **144 / 144 通过** |
| 新增关闭测试（课程结构/结构绑定/页锚/处置完整性/关系策略/隔离/统计） | **38 / 38 通过** |
| `validate_usable.py` 工程校验 | **0 错误** |
| 九科节点 structure_id 绑定 | 7,230 / 7,230 |
| 数理 source_evidence 严格页锚 | 236/236、354/354 |

新增测试文件：`quality/closure_tests.json`；执行脚本：`build/closure/closure_tests.py`。

---

## 5. 最终口径

| 指标 | 值 |
|---|---:|
| 节点 | 7,230 |
| 内容 | 12,744（fact 10,480 / explanation 2,264） |
| 语义关系 | **5,056** |
| source_evidence | **4,758（94.1%）** |
| semantic_derived | **298（5.9%）** |
| prerequisite（全部 source） | 90 |
| 跨章关系 | 445（8.8%） |
| 领域 | 53（1,121 成员 / 1,120 唯一节点） |
| 隔离 | 3,210 |
| 课程结构文件 | 9/9，SHA-256 与 V0.1-F 一致 |
| 消费测试 | 144/144 |
| 关闭测试 | 38/38 |
| 工程校验错误 | 0 |

---

## 6. Manifest、Git 与版本固化

- `manifest.json` 已纳入九科 `curriculum_structure` 哈希、各层输出哈希、模型/提示词（含 closure 脚本）哈希、关闭测试结果、数据量、Git 状态；manifest 自身 SHA-256：`56076aee5556b3dcdc4dc5d4c3e9e4a3597ce306481333c43d92d4a4df4598ea`。
- Git HEAD：`09a82c572f351c5f603f20b6670dca328ddff17b`。
- 工作区：`Preprocessing` 子模块存在 50 项既有变更（非本轮全部产生）；本轮新增 `knowledge_foundation/v0.1_usable/`。
- **未做 Git commit，原因明确**：`Preprocessing/.gitignore` 第 53 行为 `*.jsonl`，九科节点/内容/关系/来源/隔离/审计数据层全部被仓库策略忽略；只提交报告与脚本会形成“提交了但数据不在版本里”的假固化。强制 `git add -f` 40MB JSONL 会违反现有仓库策略。
- 因此本轮**以 manifest 的逐文件 SHA-256 作为版本固化**；若 Owner 要求 Git 级固化，需要先决定 `.gitignore`/LFS 策略，再一次性提交交付数据。

最终状态：

```text
MIMO CONDITIONAL_PASS BLOCKERS = CLOSED (DSH side)
CURRICULUM_STRUCTURE = 9/9, hash-identical
MATH SOURCE_EVIDENCE = 236/236 strict page hit (from 320)
PHYSICS SOURCE_EVIDENCE = 354/354 strict page hit (from 385)
TRUE_MISS = 0
REJECTED = 1 (direction error, auxiliary)
WEAK_RELATIONS = 808 (distinct)
DOMAIN_NODES = 1,121 memberships / 1,120 unique
CONSUMER TESTS = 144/144
CLOSURE TESTS = 38/38
FORMAL STATUS = WAITING FOR MIMO RE-REVIEW
```
