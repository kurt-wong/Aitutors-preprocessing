# Knowledge Foundation V0.1-usable — 九科知识体系交付报告

- 版本：`V0.1-usable`
- 输入基线：`V0.1-F`（课程框架）+ `V0.1-complete`（内容资产）
- 执行：DSH；独立复核：MIMO（待）；最终裁决：Owner
- 交付状态：**CONDITIONAL_PASS 条件已关闭 / MIMO 复核待完成**（课程结构与数理关系证据两项阻断已修复；不自我宣布 ACCEPTED）
- 边界：未重跑 OCR；未写 QCore / DeepTutor / 生产库；未覆盖任何基线目录

---

## 0. MIMO 条件关闭结果（2026-11-30）

MIMO 对 V0.1-usable 的结论是 `CONDITIONAL_PASS`，两个阻断条件及两处统计差异已在本轮关闭：

| 条件 | 处理 | 证据 |
|---|---|---|
| 课程结构目录为空 | 从 V0.1-F 逐字节复制九科文件（9/9，SHA-256 一致） | `audit/curriculum_copy.jsonl`、`quality/closure_tests.json` |
| 数理 source_evidence 页锚 | 数学 320 / 物理 385 全量处置；正式层 source_evidence 现为数学 236、物理 354，**100% 严格同页命中** | `quality/relation_dispositions_*.jsonl`、`work/closure/*_decisions.json` |
| weak 811 vs 808 | 实际 **808**（去重后 808），先前报告误用了 V0.1-complete 的 811 | `quality/reconciliation.json` |
| 领域 1,121 vs 1,120 | **1,121 条领域成员关系 / 1,120 个唯一节点**（生物 1 个节点跨两个领域）；覆盖率 15.5% | `quality/reconciliation.json` |

705 条原始数理 source_evidence 的最终去向：数学 141 保留 + 81 重锚引文 + 14 重锚页 + 83 转语义推导 + 1 驳回；物理 257 保留 + 86 重锚引文 + 11 重锚页 + 31 转语义推导。不存在“只改标签”的条目。

新增 38 项关闭测试全部通过（课程结构、结构绑定、页锚、处置完整性、关系策略、隔离、统计对账）；原 144 项消费测试仍全部通过。

**状态：DSH 侧关闭完成；最终 `ACCEPTED / FORMAL USABLE BASELINE` 仍待 MIMO 对两个条件复核后由 Owner 宣布。**

---

## 1. 结论

九科知识体系已经按“可消费”的标准建成，而不是又一份候选清单：

- **7,230 个规范知识对象**，全部具有定义、语义边界、学科类型、课程归属，`scope` 覆盖 **100%**（7,230/7,230）。
- **12,744 条正式知识内容**，按 `consumer_tier` 分为 `fact`（10,480，82.2%）与 `explanation`（2,264，17.8%）；每一条都有明确来源等级。
- **5,056 条语义关系**，其中 4,758 条（94.1%）有来源证据，298 条整科推导关系显式标记 `semantic_derived`，只能用于关联推荐。
- **53 个学科知识领域**（每科 4–6 个），来自整科语义理解，不是章节复述。
- **144/144 项下游消费场景测试 + 38/38 项关闭测试通过**；工程与契约校验 **0 错误**。
- **3,210 条隔离记录**（目录残留、非知识对象、不可验证内容）完整保留，不进入正式层。

两个诚实的限定：

1. 抽查 9 个对象，7 个通过、2 个部分通过（生物“情绪与抑郁症”页证不足、语文“离骚（节选）”仍是篇目级薄对象）；没有发现系统性伪造。
2. MIMO 独立复核尚未进行。因此本版本对外状态是 **可用候选（release candidate）**，不是“已通过独立复核的最终版”。

---

## 2. 本轮建成了什么

### 2.1 知识对象：从“名称集合”到“有身份、有边界”

对 9 科 7,324 个对象逐批做整科语义协调（249 个语义批次，覆盖 7,324/7,324，无失败）：

| 产出 | 结果 |
|---|---:|
| `scope`（研究对象/适用范围/边界） | **7,230 / 7,230（100%）** |
| `description` 重写为可判定定义 | 17,039 条字段级更新 |
| 规范化改名 | 169 个 |
| 真同义/重复合并 | 50 个对象（保留 `merged_from`） |
| 真实别名 | 4,662 个节点（64.5%） |
| 标记为“混合对象、需拆分” | 230 个（`split_candidate`，未自动拆分） |
| 判定为章节标题/目录/练习标题并隔离 | 44 个 |

示例（原文页可核）：

- 化学“碳原子的成键特点”：定义 + scope 说明“碳骨架链状/环状、H/卤素 1 键、O/S 2 键、N 3 键”，并把“有机物种类繁多的结构原因”作为边界说明。
- 物理“负功”：定义给出 `90°<α≤180°` 条件，scope 明确“负号只表示能量转移方向，比较做功多少用绝对值”。
- 政治“绝对运动与相对静止”：scope 给出“只承认运动→相对主义/诡辩；只承认静止→形而上学不变论”的边界。

### 2.2 知识内容：来源等级与消费等级分离

| `evidence_level` | 数量 | `consumer_tier` | 含义 |
|---|---:|---|---|
| `verbatim_source` | 2,292 | fact | 逐字原文 |
| `faithful_paraphrase_with_quote` | 8,188 | fact | 忠实归纳，引文可核 |
| `page_confirmed_explanation` | 1,734 | explanation | 页内可确认，但非逐字 |
| `semantic_consolidation` | 530 | explanation | 由规范定义生成，无页码，显式标注 |
| **合计** | **12,744** | | |

- 840 条不可验证内容已移入 `quarantine/`，正式层不再出现“来源不明却被当事实”的内容。
- 530 条“由节点定义生成”的内容仅用于解释，带 `generated_from_node_definition` 标记，不能引用为教材原文。
- `source_transcription` 与 `verbatim_source` 绑定；`semantic_consolidation` 永远不是 `fact`。

### 2.3 知识关系：来源证据与语义推导分级

| `evidence_level` | 数量 | 允许用途 |
|---|---:|---|
| `source_evidence` | 4,758（94.1%） | 检索、关联；`prerequisite` 可用于学习路径 |
| `semantic_derived` | 298（5.9%） | 仅“相关知识”推荐；不得作为前置门禁 |

- 关系类型：`related_to` 1,629、`part_of` 1,459、`applies_to` 691、`has_part` 322、`is_a` 313、`derives_from` 222、`contrasts_with` 217、`prerequisite` 90、`depends_on` 58、`explains` 55。
- 90 条 `prerequisite` 全部为 `source_evidence`；语义推导的前置一律改 `depends_on`。
- 808 条弱证据关系移入 `auxiliary/weak_relations.jsonl`，正式层不保留。
- 跨章关系 445 条（8.8%），由整科语义地图补充 184 条；其余仍以章内关系为主，详见第 9 节限制。

### 2.4 整科知识领域（53 个）

| 学科 | 领域 |
|---|---|
| 化学 | 物质分类/离子反应/氧化还原；物质结构与元素周期律；化学计量与溶液平衡；化学反应原理与电化学；元素化合物与无机材料；有机化学与高分子 |
| 历史 | 古代政治制度与国家治理；古代经济与社会生活；古代思想文化与科技；近现代救亡图存与革命建设；世界文明与全球联系；国际秩序与当代世界 |
| 地理 | 空间工具与地图判读；宇宙环境与地球运动；大气圈水圈运动；地表形态与自然环境；人文地理格局；区域发展与资源环境安全 |
| 思想政治 | 人类社会发展与中国特色社会主义；经济制度与高质量发展；党的领导/人民民主/依法治国；马克思主义哲学与文化创新；当代国际政治与经济；法治生活与科学思维 |
| 数学 | 集合逻辑与不等式；函数/指数对数/导数；三角函数与平面向量；立体几何与空间向量；解析几何；数列/计数/概率统计 |
| 物理 | 力与运动；曲线运动/圆周运动/万有引力；功能量与动量；静电场与恒定电流；磁场/电磁感应/交变电流；振动波动/光/热与量子 |
| 生物 | 细胞结构与物质基础；细胞代谢与生命历程；遗传规律与信息传递；生命活动调节；生态与生物多样性；生物技术与工程 |
| 英语 | 词汇形态与构词；句子成分与从句；谓语与非谓语；特殊句法与语义；阅读语篇与解题；写作与听力输出 |
| 语文 | 语言文字规范；文言文与古代文化；古代诗歌与名句；现代文阅读；写作与整本书阅读 |

领域清单覆盖 1,120 个唯一核心对象（1,121 条领域成员关系，15.5%），是“核心领域地图”，不是全量分类树；其余对象通过课程结构与关系网络定位。

---

## 3. 九科交付规模

| 学科 | 节点 | 内容 | 关系 | 领域 | 跨章关系 | 隔离 |
|---|---:|---:|---:|---:|---:|---:|
| 化学 | 714 | 1,423 | 550 | 6 | 80 | 105 |
| 历史 | 1,378 | 2,716 | 1,148 | 6 | 120 | 88 |
| 地理 | 723 | 1,233 | 541 | 6 | 46 | 84 |
| 思想政治 | 1,030 | 2,395 | 1,017 | 6 | 108 | 138 |
| 数学 | 678 | 750 | 341 | 6 | 26 | 1,116 |
| 物理 | 841 | 1,178 | 411 | 6 | 29 | 1,070 |
| 生物 | 754 | 1,433 | 603 | 6 | 27 | 85 |
| 英语 | 456 | 773 | 192 | 6 | 2 | 478 |
| 语文 | 656 | 843 | 253 | 5 | 7 | 46 |
| **合计** | **7,230** | **12,744** | **5,056** | **53** | **445** | **3,210** |

隔离构成：`V0.1-complete` 既有隔离 2,326 条 + 本轮判定非知识对象 44 个 + 不可验证内容 840 条 = 3,210 条。全部保留原记录与原因，可审计，不进入正式检索。

---

## 4. 下游消费契约（已交付并测试）

`consumer_contract.md` / `consumer_contract.json` 明确：

- `fact`：可作教材知识展示/引用，必须保留来源页与引文。
- `explanation`：只能作为解释/教学辅助，必须标注“归纳/解释”，不得冒充原文。
- `prerequisite`：只允许 `source_evidence`；`semantic_derived` 只能做关联推荐。
- `quarantine/`、`auxiliary/` 默认不返回；管理端审计读取需带隔离标记。
- 名称查询先 canonical 后 aliases；歧义返回全部，不自动取第一个。
- 题目映射：题目 → `node_id` → `structure_id`，题目侧存映射，不反向新建知识对象。

### 消费场景测试（144/144 + 38/38 通过）

每科 16 项，覆盖任务 8.5 的 9 类场景：

1. 名称 → 对象；2. 对象 → 内容；3. 章节 → 对象；4. 对象 → 关系；5. 前置关系策略；6. 正式层无 unverified；7. 隔离数据不泄漏；8. 别名解析；9. 相似但不同对象保持独立。

结果：`quality/usability_tests.json`，**passed 144 / failed 0**。

---

## 5. 逐条回答交付问题

**1. 九科知识体系是否全部建成？**
是，DSH 侧建设完成：九科均有课程结构、规范对象、分级内容、分级关系、来源证据、隔离层、消费契约与测试。唯一未完成的是任务规定的外部 MIMO 复核，不属于建设缺口。

**2. 每科的知识组织是否成立？**
每科 4–6 个知识领域覆盖核心结构，课程结构保持 V0.1-F 不变，对象通过 `structure_id` 回到章节；九科无空章、无未落章对象。领域是核心地图，不是全量分类树。

**3. 知识对象是否具有合理的身份、边界和粒度？**
`scope` 100% 覆盖；169 个名称规范化；50 个重复对象合并；230 个“疑似混合对象”被标记而非强行拆分；44 个章节/目录标题被隔离。粒度问题仍未清零，见第 9 节。

**4. 知识内容是否准确、可信且可用？**
82.2% 为 `fact`（逐字或引文可核），17.8% 为 `explanation`（页内确认或定义生成），全部带等级；840 条不可验证内容已隔离。没有把模型解释标成教材原文。

**5. 知识关系是否表达真实联系？**
94.1% 有来源证据；298 条整科推导关系单独分级，只能做关联推荐；90 条前置关系全部有来源证据；跨章关系 445 条，较 V0.1-complete 的 397 条增加并显式区分来源。数理 705 条原 source_evidence 已逐条处置并重锚页/引文。

**6. 来源证据与可信状态是否清楚？**
每条内容有 `evidence_level`、`consumer_tier`、`origin_verified`；每条关系有 `evidence_level`、`consumer_use`；节点有 `scope`、`semantic_status`、`quality_flags`。生成内容无页码，不伪造 provenance。

**7. 下游消费契约是否形成并通过实际测试？**
已形成 `consumer_contract.md` + `.json`，9 类场景 144 项测试全部通过（`quality/usability_tests.json`）。

**8. 是否可以作为后续题目映射和学习系统的基础？**
可以：对象 ID 稳定、别名可查、章节可回溯、内容分级、关系分级、隔离排除。前提是下游按契约过滤；若把 `explanation` 当事实或把 `semantic_derived` 当前置，会误用。

**9. 最终版本的目录、哈希、规模与 Git 状态？**
见 `manifest.json`（输入/输出哈希、模型、提示词、数据量）与第 10 节。Git HEAD `09a82c572`；工作区 `Preprocessing` 子模块有未提交变更（本轮新增版本），`DeepTutor` 的变更不是本轮产生；`_acl_reports/` 是本次修复目录权限的备份，不属于知识交付。

**10. MIMO 独立复核的最终结论？**
尚未进行。本报告不代替 MIMO，也不声称已通过。MIMO 应按任务第十节独立检查本目录，而不是复述本报告。

---

## 6. 与 V0.1-complete 的差异

| 项目 | V0.1-complete | V0.1-usable |
|---|---:|---:|
| 节点 | 7,324 | 7,230（合并 50、隔离 44） |
| `scope` 非空 | 0 | 7,230 |
| 内容 | 13,092 | 12,744（隔离 840、补 530 条解释） |
| 内容分级 | 4 级 `origin_verified` | 4 级证据 + 2 级消费 |
| 关系 | 5,844 | 5,056（弱关系移出、整科关系补入、数理页锚修复） |
| 关系分级 | 无 | `source_evidence` / `semantic_derived` |
| 跨章关系 | 397 | 445 |
| 消费契约 | 无 | 有，144 项测试通过 |
| 正式层 unverified | 840 | 0 |

---

## 7. 复现

```powershell
$py = "C:\Users\Kurtw\AppData\Local\Programs\Python\Python312\python.exe"
$b  = "...\v0.1_usable\build"
& $py "$b\scope_batches.py" --workers 12
& $py "$b\cluster_merges.py"
& $py "$b\subject_maps.py"
& $py "$b\assemble_usable.py"
& $py "$b\validate_usable.py"
& $py "$b\consumer_tests.py"
& $py "$b\semantic_spotcheck.py"
& $py "$b\summary.py"
& $py "$b\manifest.py"
```

语义批次有 LLM 随机性（temperature 0, seed 42），不保证逐字节一致；对象 ID 稳定，合并保留 `merged_from`。

---

## 8. 交付物

`Preprocessing/knowledge_foundation/v0.1_usable/`

- `README.md`、`FINAL_REPORT.md`、`consumer_contract.md`、`consumer_contract.json`
- `curriculum_structure/`、`knowledge_nodes/`、`knowledge_contents/`、`knowledge_relations/`
- `provenance/`、`quarantine/`、`auxiliary/`
- `schema/`、`quality/`、`audit/`、`manifest.json`
- `build/`（全部构建与验证脚本）、`work/`（语义批次原始输出，可追溯）

---

## 9. 仍然存在的限制（不阻塞使用，但必须知道）

1. **MIMO 未复核**：这是任务 D 条要求，不能由 DSH 代替；当前状态是 release candidate。
2. **无学科专家 Gold**：9 个抽查 7 通过、2 部分通过；专家逐科抽检仍是正式验收的一部分。
3. **230 个 `split_candidate` 未自动拆分**：强行拆分会产生新对象、需要新证据；当前保留原对象并标记，供后续有证据时拆分。
4. **298 条 `semantic_derived` 关系**：只有整科语义理由，没有逐字引文，只能做关联推荐，不能做前置门禁。
5. **跨章关系仍偏少（445，8.8%）**：九科知识网络仍以章内关系为主；不是数量目标，但“整科网络”尚未完全形成。
6. **领域地图不是全量分类**：53 个领域覆盖 1,120 个唯一核心对象（1,121 条成员关系，15.5%），其余对象靠章节与关系定位。
7. **合并/定义/边界由 LLM 整科协调 + 程序校验生成**：有审计、有来源约束，但不等同于学科专家逐条审定。

---

## 10. 最终状态

```text
VERSION              = V0.1-usable
STATUS               = CONDITIONAL_PASS CLOSURE COMPLETED / MIMO RE-REVIEW PENDING
NODES                = 7,230
SCOPE COVERAGE       = 100%
CONTENTS             = 12,744 (fact 10,480 / explanation 2,264)
RELATIONS            = 5,056 (source 4,758 / derived 298)
CROSS-CHAPTER RELS   = 445 (8.8%)
DOMAINS              = 53
QUARANTINED          = 3,210 (retained, auditable)
SCHEMA/CONTRACT ERR  = 0
CONSUMER TESTS       = 144/144 passed
CLOSURE TESTS        = 38/38 passed
OCR RERUN            = NO
QCORE / DEEPTUTOR    = NO WRITES
BASELINES OVERWRITTEN= NO
MIMO REVIEW          = RE-REVIEW PENDING
GIT HEAD             = 09a82c572
```
