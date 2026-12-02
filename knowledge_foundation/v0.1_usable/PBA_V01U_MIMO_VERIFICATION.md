# PBA V0.1-usable MIMO 独立复核报告

- 版本对象：`Preprocessing/knowledge_foundation/v0.1_usable/`（Knowledge Foundation V0.1-usable）
- 复核方：MIMO（独立复核，不代执行）
- Owner：Kurt｜执行方：DSH
- 日期：2026-11-30
- 依据任务书：`AITUTORS-NINE-SUBJECT-KNOWLEDGE-SYSTEM-COMPLETION-01`
- DSH 自评：`USABLE / RELEASE CANDIDATE`（待 MIMO）
- **MIMO 总判：`CONDITIONAL_PASS`（有条件通过）**

状态词口径：`PASS` / `CONDITIONAL_PASS` / `FAIL` / `INSUFFICIENT_EVIDENCE`。  
本报告基于 MIMO **独立重算、不变量全量检查、OCR 对照抽样与消费冒烟**，不复述 DSH 报告为据。

---

## 0. 一句话结论

**知识对象边界（scope）、内容消费分级、关系分级、隔离与消费契约等本轮核心建设目标已实质达成且可独立复核；但交付包 `curriculum_structure/` 为空目录（与 README/契约声明不符），且 `source_evidence` 关系引文在声明页的可定位率显著低于“96.4% 有证据”的字面印象——总判 `CONDITIONAL_PASS`。**

- 不是 `FAIL`：七层核心资产（节点/内容/关系/scope/分级/隔离/契约+测试）计数与硬不变量全过，语义抽样未见系统性伪造。  
- 不是无条件 `PASS`：课织层交付缺口 + 关系证据页锚质量问题必须先修。

---

## 1. 独立重算（与 DSH 对照）

| 指标 | DSH | MIMO 独立重算 | 结果 |
|---|---:|---:|---|
| 节点 | 7,230 | **7,230** | PASS |
| 内容 | 12,744 | **12,744** | PASS |
| 语义关系 | 5,057 | **5,057** | PASS |
| 隔离 | 3,210 | **3,210**（节点 802 / 内容 2,408） | PASS |
| `scope` 非空 | 7,230 (100%) | **7,230 / 7,230**；空/过短/≈description = **0** | PASS |
| 唯一 ID | — | 节点/内容/关系 **0 重复** | PASS |
| 悬空引用 | 0 | **0**（content→node / rel 端点） | PASS |
| `object_kind=knowledge` | — | **7,230 / 7,230** | PASS |
| fact / explanation | 10,480 / 2,264 | **一致** | PASS |
| evidence_level 四类 | 2292/8188/1734/530 | **一致** | PASS |
| source_evidence / semantic_derived | 4,873 / 184 | **一致** | PASS |
| 跨章关系 | 445 (8.8%) | **445**（按 structure_id 重算） | PASS |
| 领域 | 53 | **53**（8×6 + 语文 5） | PASS |
| aliases 非空节点 | 4,662 | **4,662** | PASS |
| split_candidate | 230 | **230** | PASS |
| merged_from | 50 | **50** | PASS |
| 消费测试 | 144/144 | **144/144**（字段 `pass:true`） | PASS |
| 工程 validation errors | 0 | `errors=[]` | PASS |

分科节点/内容/关系/隔离与 `quality/summary.json`、`FINAL_REPORT.md` 表一致。

---

## 2. 硬不变量（全量，MIMO）

| 不量 | 结果 |
|---|---|
| `prerequisite` ⇒ `evidence_level=source_evidence` | **92/92，违例 0** |
| `consumer_tier=fact` ⇒ evidence ∈ {verbatim, faithful_paraphrase_with_quote} | **违例 0** |
| `evidence_level=semantic_consolidation` ⇒ tier=explanation | **违例 0** |
| `content_origin=source_transcription` ⇒ verbatim_source | **违例 0** |
| 正式层 `unverified` / `unverified_source` | **0** |
| 正式层 weak/uncertain 关系 | **0**（808 条在 `auxiliary/weak_relations.jsonl`） |
| 隔离 ID ∩ 正式层 ID（化学抽查） | **0** |
| `reasoning_summary` 非空 | **恰 = semantic_derived 184**（与分级一致，非全空） |
| fact 抽样 body/quote 在声明页 | **54/54 OK**（九科分层） |

**结论：消费契约的机器可执行硬规则在数据层成立 = PASS。**

---

## 3. 边界与基线

| 检查 | 结果 |
|---|---|
| `v0.1_final` 化学框架文件 | 仍在，sha `bb43c16ef1ca…` |
| `v0.1_complete` 化学节点 vs 其 RUN_MANIFEST | **MATCH**（输入未被覆盖） |
| 重跑 OCR / 写 QCore / DT | 交付包与报告未见；MIMO 未发现生产写入痕迹 |
| `parent_node_id` | 全 0——任务允许不强制填满，**不升为缺陷** |

---

## 4. 关键缺陷（MIMO）

### 4.1 `curriculum_structure/` 为空目录 — **交付缺口（条件 1）**

- 磁盘：`v0.1_usable/curriculum_structure/` **0 个文件**。  
- `README.md` 声称「九科课程结构（V0.1-F 副本）」；`consumer_contract.md` 将课织层指向 `curriculum_structure/*.json`。  
- **声明与实物不符。**  
- 节点侧仍有 `structure_id` / `chapter_name`，且 `cs01:` / `csf:` ID **均存在于 `v0.1_final`**（化学 `csf` 2/2、语文 11/11、地理 6/6 可解析；`chapter_name` 与框架名 100% 命中）。  
- **影响**：按契约读课织的下游会读到空目录；章节全量遍历不能仅靠本包自洽完成（须回退 `v0.1_final`）。  
- **修复成本低**：从 `v0.1_final/subjects/*/curriculum_structure.json` 逐字节复制入本目录，或改契约显式指向 `v0.1_final` 并写入 manifest。

### 4.2 `source_evidence` ≠ 「引文在声明页可定位」 — **条件 2**

契约写明 source_evidence =「有页 + 引文，且引文支持该关系」。MIMO 对数学/物理 **全部** `source_evidence` 做页文本对照（norm → loose → 他页 → partial）：

| 学科 | source_evidence | 严格/宽松同页命中 | 错页可定位 | 仅部分命中 | **真未命中** |
|---|---:|---:|---:|---:|---:|
| 数学 | 320 | 199（62%） | 13 | 25 | **83（26%）** |
| 物理 | 385 | 300（78%） | 7 | 17 | **61（16%）** |

真未命中样例（数学）：`方法：列举法、描述法`、`转化为整式不等式(组)`、目录式标题串等——更像**标题/提纲行或跨页拼接**，不足以支撑「引文支持该关系」。  
错页样例：声明页与 loose 命中页差 1–数页（页码偏移）。

**含义**：  
- 「96.4% source_evidence」是**分级标签覆盖率**，不是**页级证据复核通过率**。  
- 数理仍是重灾区（与 complete 轮一致）。  
- 修复：重锚页码 / 改写引文至页内连续片段 / 降级 `semantic_derived` 或移入 auxiliary；禁只改标签不改证据。

### 4.3 次要不一致

| 项 | DSH | MIMO | 说明 |
|---|---:|---:|---|
| `auxiliary/weak_relations` | 811（报告） | **808** | 差 3，建议对账 |
| 领域覆盖节点 | 1,121（15.5%） | **1,120 / 7,230 ≈15.5%** | 领域 `node_ids` 悬空 **0**；差 1 可忽略或对账 |
| 无专家 Gold / 230 未拆 / 跨章 8.8% | 已披露 | 同意披露 | 非本轮伪造问题 |

---

## 5. 语义质量 — MIMO 抽样

### 5.1 `scope`（本轮相对 complete 的最大跃迁）

- 启发式：空 0、len&lt;15 为 0、与 description 全等 0；len≥30 = 6,497。  
- 九科各抽样阅读：scope 普遍给出**适用条件 / 与相邻对象区别 / 退化情形**，不是定义复读。  
  例：物理「位移中点瞬时速度」scope 限定匀变速并区别中间时刻；政治「政府的经济职能」scope 写明范围大于宏观调控；数学「抛物线定义」scope 写定点不得在定直线上。  
- **判定：scope 语义边界建设 = PASS（抽样级；非专家 Gold）。**

### 5.2 节点 + fact 内容深读（每科 2 条）

化学不成盐氧化物 / 官能团保护、历史三大工人运动 / 劳作方式演变、地理地壳 / 中国气候类型、政治道路 / 劳动者权利、数学（含 split_candidate 与 thin_description 标记如实）、物理等温变化实验 / 普朗克常量、生物生态恢复 / 转基因成果、英语 with / 形容词比较等级、语文劳动光荣 / 散文阅读方法——**定义可判、scope 有边界、fact 可回页**；`split_candidate`、`thin_description` 标记与披露一致。  
**未发现系统性伪造或目录伪节点回流。**

### 5.3 关系语义（分级后）

- 正式层无 weak/uncertain；`semantic_derived` 均带 `reasoning_summary`（例：加速度定义→牛顿第二定律）。  
- 高置信 source_evidence 样例在 complete 轮已读过合理；本轮新增问题是 **页锚**（§4.2），不是「凭空造边」为主。  
- 跨章 445 条按真实 structure 差计算，非配额凑数。

### 5.4 领域地图

53 域均有 description + node_ids；node_ids 全部落在正式节点；覆盖 ~15.5% 核心对象——与「核心地图非全量树」披露一致。域级 gaps 清单存在（质量附带，非阻断）。

---

## 6. 下游消费 — MIMO 冒烟（非只读 DSH 测试文件）

| 场景 | MIMO 结果 |
|---|---|
| 别名→对象（化学「氢能源」） | 1 hit，含 self |
| 节点→fact/explanation | 可分离返回 |
| `prerequisite` 过滤 | 化学 10/10 均 source_evidence |
| 隔离不进正式 ID | 重叠 0 |
| 契约课织路径 `curriculum_structure/*.json` | **失败：目录空（§4.1）** |
| DSH `usability_tests.json` | 144/144 `pass:true`（字段名是 `pass` 非 `passed`） |

**结论：知识层消费规则可执行；课织层按契约消费当前不可用。**

---

## 7. 分项裁决

| 分项 | 裁决 | 依据 |
|---|---|---|
| 计数 / ID / 引用 / 分级不变量 | **PASS** | 全量重算 |
| scope 语义边界 | **PASS**（抽样） | 100% 覆盖 + 质量阅读 |
| 内容 fact/explanation 分离 | **PASS** | 违例 0 + fact 页抽样 54/54 |
| 关系分级与 prereq 硬规则 | **PASS** | 违例 0；正式层无 weak |
| 关系 source_evidence 页级真实性 | **CONDITIONAL** | 数 26% / 物 16% 真未命中声明页 |
| 消费契约 + 测试机制 | **CONDITIONAL** | 测试 144/144 过，但课织路径空目录 |
| 课织层交付完整性 | **FAIL（本项）** | `curriculum_structure/` 0 文件，与 README/契约不符 |
| 隔离 / auxiliary / audit / manifest | **PASS** | 3,210 + 230/840/808 + 九科 audit + hash |
| 基线未覆盖 | **PASS** | complete/final 抽查 intact |
| 专家 Gold / 全量关系语义 | **INSUFFICIENT_EVIDENCE** | 任务已允许无 Gold 交付，不阻断 CONDITIONAL |
| **总判** | **`CONDITIONAL_PASS`** | 见 §8 |

---

## 8. `CONDITIONAL_PASS` 解除条件

1. **【阻断】补齐 `curriculum_structure/`**：自 `v0.1_final/subjects/*/curriculum_structure.json` 逐字节复制九科文件入本目录；或修订 `consumer_contract.md`/`README.md`/`manifest.json` 显式改指 `v0.1_final` 并说明「本包课织外置」。二者取一，**禁止继续空目录 + 文案称已有副本**。  
2. **【阻断】`source_evidence` 页锚修复（至少数理，建议九科全量脚本）**：  
   - 真未命中 / 错页：重锚 `page` 或重写 `evidence_quote` 为页内连续片段，或降级 `semantic_derived` / 移 `auxiliary`；  
   - 修完后 MIMO 复抽数理 `source_evidence` 页命中率（目标：真未命中 → 0 或仅剩已披露的 OCR 不可定位白名单）。  
3. **【对账】** `weak_relations` 808 vs 报告 811；领域节点 1120 vs 1121。  
4. **保持披露**（不阻断）：无专家 Gold；230 `split_candidate` 未拆；跨章 8.8%；`parent_node_id` 空。

条件 1–2 完成并经 MIMO 复核前：  
- 可作 **候选消费底座**（节点/内容/关系/scope/契约规则）；  
- **不可**宣称「课织+知识全层自洽交付完成」；  
- **不启** 169 V2 / QCore 正式写入。

---

## 9. 对 DSH 自评的核对

| DSH 表述 | MIMO |
|---|---|
| RELEASE CANDIDATE，不自我关闭 | **正确** |
| 7,230 / 12,744 / 5,057 / 3,210 / scope 100% | **独立重算一致** |
| fact 10,480 / explanation 2,264；四级 evidence | **一致** |
| 4,873 source_evidence / 184 derived；92 prereq 全 source | **标签一致**；但 source 的**页级真实性**见 §4.2 |
| 840 unverified 出正式层 | **正式层 0，auxiliary 840** |
| 144/144 消费测试 | **成立**；MIMO 另做冒烟，课织路径除外 |
| 53 领域 / 445 跨章 | **一致** |
| 限制 1–7（无 MIMO、无 Gold、230 未拆、184 derived、跨章、领域非全量、LLM 生成） | **披露充分，同意保留** |
| 「按可消费标准建成」 | **知识层大体成立**；**课织目录空 = 文案与实物不符，DSH 未披露** |

**DSH 未披露的 MIMO 加严点**：①`curriculum_structure/` 空；②`source_evidence` 数理页锚真未命中约 16–26%；③weak 808/811 计数边沿。

---

## 10. 给 Owner

1. **采纳总判 `CONDITIONAL_PASS`**；先要求 DSH 做 §8 条件 1–2（小范围、可脚本化，非九科推倒）。  
2. 条件解除后可宣布 **V0.1-usable 当前正式可用基线**，再谈题目映射。  
3. 专家抽检（数/物/语附录）仍建议保留为后续质量项，不挡本轮条件关闭。  
4. 下一步仍**不是**再改 V0.1-F 框架。

---

## 11. MIMO 工作声明

- 独立重算：九科计数、唯一性、引用、全部消费/关系硬不变量、跨章、领域 ID、隔离。  
- 独立对照：OCR `merged.md` 页文本复核 fact 抽样与数理 source_evidence 全量页锚。  
- 独立消费冒烟：别名/内容/prereq/隔离/课织路径。  
- 未改交付数据；未写 QCore/DT；验证脚本在 `AITutors/_dsh/mimo_verify/`。  

```text
MIMO_VERDICT = CONDITIONAL_PASS
NODES/CONTENTS/RELS = 7230 / 12744 / 5057  (recounted)
SCOPE = 7230/7230 (quality sample OK)
TIER/PREREQ/UNVERIFIED INVARIANTS = 0 violations
CONSUMER TESTS (DSH) = 144/144
CURRICULUM_STRUCTURE_DIR = EMPTY  ← blocking
SOURCE_EVIDENCE TRUE_MISS = math ~26% / physics ~16%  ← blocking
DOMAINS = 53; CROSS_CHAPTER = 445
BASELINES = intact
QCORE/DT = no writes observed
```

**停等 Owner 终裁。** MIMO 不代 Owner 宣布 ACCEPTED，不自开修复轮。
