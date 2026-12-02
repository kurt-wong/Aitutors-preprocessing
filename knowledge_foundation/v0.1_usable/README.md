# Knowledge Foundation V0.1-usable

九科高中知识体系的当前可用交付版本。

- 课程框架基线：`../v0.1_final/`（V0.1-F，未修改）
- 内容基线：`../v0.1_complete/`（只读输入，未覆盖）
- 本版本：`V0.1-usable`，状态见 `FINAL_REPORT.md`
- 消费规则：**先读 `consumer_contract.md`，再读数据。**

## 目录

| 路径 | 内容 |
|---|---|
| `curriculum_structure/` | 九科课程结构（V0.1-F 副本） |
| `knowledge_nodes/` | 九科规范知识对象（身份、定义、边界、别名） |
| `knowledge_contents/` | 正式可消费内容，按 `consumer_tier` 分级 |
| `knowledge_relations/` | 语义关系，按 `evidence_level` 分级 |
| `provenance/` | 页/块/bbox 来源证据 |
| `quarantine/` | 隔离内容（目录残留、不可验证内容、非知识对象） |
| `auxiliary/` | 不可验证内容、弱关系、拆分候选；仅供审计/二次加工 |
| `schema/` | 正式 Schema |
| `quality/` | 整科语义地图、覆盖统计、校验、消费场景测试 |
| `audit/` | 从 V0.1-complete 到 V0.1-usable 的字段级变更 |
| `manifest.json` | 输入/输出哈希、模型、数据量、Git 状态 |

## 最小读取示例

```python
import json, pathlib
base = pathlib.Path(".../v0.1_usable")
nodes = [json.loads(l) for l in (base/"knowledge_nodes"/"chemistry.jsonl").read_text(encoding="utf-8").splitlines()]
contents = [json.loads(l) for l in (base/"knowledge_contents"/"chemistry.jsonl").read_text(encoding="utf-8").splitlines()]
by_node = {}
for c in contents:
    for nid in c["related_node_ids"]:
        by_node.setdefault(nid, []).append(c)
n = next(x for x in nodes if by_node.get(x["node_id"]))
print(n["canonical_name"], "|", n["scope"])
for c in by_node[n["node_id"]]:
    print(c["consumer_tier"], c["evidence_level"], c["body"][:80])
```

## 复现

```powershell
$py = "C:\Users\Kurtw\AppData\Local\Programs\Python\Python312\python.exe"
$b  = "...\v0.1_usable\build"
& $py "$b\scope_batches.py" --workers 12
& $py "$b\cluster_merges.py"
& $py "$b\subject_maps.py"
& $py "$b\assemble_usable.py"
& $py "$b\validate_usable.py"
& $py "$b\consumer_tests.py"
& $py "$b\manifest.py"
```

## 边界

- 未重跑 OCR；未写 QCore / DeepTutor / 生产库；未覆盖基线目录。
- 语义由 LLM 整科协调 + 程序校验生成，不等同于学科专家逐条审定；`consumer_contract.md` 给出安全使用规则。
- 不可验证内容、弱证据关系不进入正式层，保留在 `quarantine/`、`auxiliary/` 可审计。
