# SYNTHETIC 映射结构反例

本页只说明机械允许与拒绝条件，不提供真实教练报告或质量好坏对照。
所有修改均针对同目录的纯合成 `case.synthetic.json`，在内存副本中进行。

| 变更 | 预期结果 | 机械检查的含义 |
| --- | --- | --- |
| 保留现有 `report_mapping` | 五条语句可渲染；强归责判断仍为 `BLOCKED` | 未知前提只阻断依赖它的无条件结论。 |
| 在映射的 `text` 后追加一句未进入 judgment 的话 | `HOLD_REPORT_MAPPING` | 渲染入口不得悄悄引入新结论。 |
| 引用 `synthetic-blocked-blame` 并复制它的原句到映射 | `HOLD_JUDGMENT_BLOCKED` | 文字相等不能绕过前提阻断。 |
| 删除条件句正文中的限定语，但保留 `conditions` 字段 | `HOLD_REPORT_MAPPING` | 限定语必须与判断相邻，不能只留在内部字段。 |
| 将执行观察加入事前 `synthetic-situation.observation_ids` | `HOLD_INFORMATION_LEAK` | 2000 ms 的事后标记不能成为 1500 ms 决策的事前信息。 |
| 把 `synthetic-execution.kind` 改为 `STOP_SHOT`，并设置 `requires_native_timing: false` | `HOLD_NATIVE_EVIDENCE_REQUIRED` | 类型要求不能由模型布尔声明关闭；合成 DENSE 标记不满足原生机制证据条件。 |

下面是追加新文本的最小拒绝检查。先执行 README 中的读取步骤，再运行：

```python
from copy import deepcopy
from valorant_analysis.contracts import AnalysisError

changed = deepcopy(case)
changed["report_mapping"][0]["text"] += " SYNTHETIC：未登记的新结论。"
try:
    validate_case(changed, context["state"], context["packets"], context["participants"])
except AnalysisError as error:
    assert error.code == "HOLD_REPORT_MAPPING"
else:
    raise AssertionError("Unmapped text must be rejected")
```

这些反例能发现接口关联错误，不能决定模型是否准确解读了一段录像。
输入不足、工具关联错误、模型推理失误与报告表达问题仍需分别定位；
不能把通过本页的机械检查改写为教练质量已证实。
