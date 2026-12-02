# V0.1-usable 下游消费契约

- 版本：`V0.1-usable`
- 适用对象：QCore 题目知识映射、DeepTutor 学习分析、NLP 知识图谱、检索与 RAG
- 数据根：`Preprocessing/knowledge_foundation/v0.1_usable/`
- 原则：**能读到 ≠ 能当事实用。** 每条数据都带状态；下游必须按状态消费，而不是把 JSONL 当无差别知识库。

## 1. 数据层与职责

| 层 | 文件 | 用途 |
|---|---|---|
| 课程结构 | `curriculum_structure/*.json` | 课程组织；不含知识语义 |
| 知识对象 | `knowledge_nodes/*.jsonl` | 学科知识实体（身份、定义、边界、别名） |
| 知识内容 | `knowledge_contents/*.jsonl` | 可消费内容，按 `consumer_tier` 分级 |
| 知识关系 | `knowledge_relations/*.jsonl` | 语义关系，按 `evidence_level` 分级 |
| 来源 | `provenance/*.jsonl` | 页/块/bbox 证据；生成内容无页码 |
| 隔离 | `quarantine/*.jsonl` | 不得进入正式检索 |
| 辅助 | `auxiliary/*.jsonl` | 不可验证内容、弱关系、拆分候选；只供审计/二次加工 |

## 2. 内容分级（必须遵守）

`knowledge_contents[].consumer_tier`：

| tier | 允许的 `evidence_level` | 下游用法 |
|---|---|---|
| `fact` | `verbatim_source`、`faithful_paraphrase_with_quote` | 可作为教材知识展示/引用；必须保留 `source_refs` 与引文 |
| `explanation` | `page_confirmed_explanation`、`semantic_consolidation`、`normalized_explanation` | 只能作为解释/教学辅助展示，必须标注“归纳/解释”，**不得冒充教材原文** |

硬规则：

1. `source_transcription` 只出现在 `evidence_level=verbatim_source`。
2. `semantic_consolidation`（由节点定义生成）没有页码，不得被引用为教材依据。
3. `quarantine/` 与 `auxiliary/` 中的内容默认不返回；审计模式可返回但必须带 `quarantined=true`。
4. 同一节点有多条内容时，`fact` 优先；不得把 `explanation` 拼进“教材原文”。

## 3. 关系分级

`knowledge_relations[].evidence_level`：

| 级别 | 含义 | 允许用途 |
|---|---|---|
| `source_evidence` | 有页 + 引文，且引文支持该关系 | 检索、关联推荐；`prerequisite` 可用于学习路径 |
| `semantic_derived` | 整科语义理解生成，无逐字引文，`reasoning_summary` 说明理由 | 只能用于“相关知识”推荐；**不得用于前置判定/路径门禁** |

硬规则：

1. `relation_type=prerequisite` 必须 `evidence_level=source_evidence`；由语义推导的前置已改为 `depends_on`。
2. 弱证据关系（`weak_evidence`）已移入 `auxiliary/weak_relations.jsonl`，正式层不存在。
3. 不得把 `related_to` 当作前置；不得把同章相邻当关系。

## 4. 知识对象

- 正式层节点全部 `object_kind=knowledge`；章节标题、目录条目、练习题标题已在 `quarantine/`。
- `canonical_name` 是主名称；`aliases` 是真实同义表达/符号。查询应先精确匹配 canonical，再匹配 aliases。
- `scope` 是语义边界（研究对象/适用范围/限定条件）；`scope_missing` 标记表示该对象尚未形成可靠边界，下游不得自行补写。
- `description` 是定义；`confidence` 是模型置信度，**不是事实正确概率**。
- `merged_from` 记录被合并的旧 ID；旧 ID 不再作为独立对象返回。
- `structure_id`/`chapter_name` 是主课程位置；`related_chapter_ids` 是同一对象出现的其他章节。

## 5. 查询规则

1. **名称查询**：去空白/标点后精确匹配；命中多个对象时返回全部并给出消歧信息，不得自动取第一个。
2. **章节查询**：按 `structure_id` 取节点；需要全量时同时检查 `related_chapter_ids`。
3. **节点内容**：按 `consumer_tier` 排序（fact 在前），返回 `evidence_level` 与 `source_refs`。
4. **相关关系**：默认只返回正式层；`semantic_derived` 必须带 `derivation` 与 `reasoning_summary`。
5. **隔离排除**：正式检索默认不读 `quarantine/`、`auxiliary/`；管理端可按 ID 审计读取。
6. **同义/近义**：只能用 `aliases` 合并；不得用字符串相似度直接合并两个正式对象。

## 6. 与 QCore / DeepTutor 的映射

- 题目知识映射：题目 → `node_id`（可多对多）→ `structure_id`；映射结果存题目侧，不反向改知识对象。
- 不得因题目需要而新建知识对象；缺口记录为 `mapping_gap`，进入知识体系增量流程。
- 学习路径：只用 `relationship=prerequisite AND evidence_level=source_evidence`。
- 推荐/关联：可用 `semantic_derived`，但必须向用户标注“关联推荐”，不得称为“前置必修”。
- 学生端展示：`fact` 可标注来源页；`explanation` 必须显示“归纳”标识；`scope_missing` 对象不得用于强断言。

## 7. 版本与变更

- `node_id`、`content_id`、`relation_id` 在本版本内稳定；合并时保留 `merged_from`，不回收旧 ID 给新对象。
- 后续修订以新版本目录交付，不原地覆盖本版本。
- 任何状态升级（explanation→fact）必须有新增来源证据，不得只改标签。

## 8. 最小使用示例

```python
# 1) 名称 -> 对象（含别名，歧义返回全部）
def find_nodes(name, nodes):
    key = normalize(name)
    return [n for n in nodes if key in {normalize(n["canonical_name"])} | {normalize(a) for a in n["aliases"]}]

# 2) 对象 -> 可信内容
facts = [c for c in contents if node_id in c["related_node_ids"] and c["consumer_tier"] == "fact"]

# 3) 学习路径只取有来源证据的前置
path_edges = [r for r in relations if r["relation_type"] == "prerequisite" and r["evidence_level"] == "source_evidence"]
```
