# SYNTHETIC 决策合同机械示例

这里仅有公开的纯合成输入，用于检查引用、依赖、信息截止与确定性渲染。
它不是内部报告、真实录像衍生物、教练质量样板或模型效果评测集。

- `case.synthetic.json`：一个单来源案例，包含事前标记、条件选项、独立的事后执行与结果，以及训练字段的机械演示。
- `context.synthetic.json`：`validate_case` 所需的纯内存 `state`、`packets` 和 `participants`。它不是可以注册进真实 run 的媒体包。
- `mapping-counterexamples.md`：合法映射与必须拒绝的结构变更；不比较教练文风或质量。

所有身份、毫秒坐标、证据 ID、SHA256 占位值和状态均为虚构测试值。
没有图像、视频、声音、地图或英雄机制。`OBSERVED`、`CONFIRMED`、
`viewed: true` 和 `readable: true` 只是在演练现有接口的合成声明字段，
不能当成已解码、已观看、人工确认或事实成立的收据。

案例的信息截止为 1500 ms；只有 1000 ms 的合成标记进入 `DECISION`。
2000 ms 的执行标记和 2500 ms 的结果分别留在 `EXECUTION` 与 `OUTCOME`。
曝光模式保留为 `AUDIT_ONLY_EXPOSURE_UNKNOWN`，没有把包含事后字段的输入声称为盲评。
五项未知前提阻断 `synthetic-blocked-blame`，不阻断无关的标记描述。
`synthetic-conditional` 将五项前提明确保留为条件，且正文与条件字段保持一致。

在项目根目录执行下面的 Python 代码，无需 FFmpeg、模型凭据或网络；该检查只读取 JSON：

```python
import json
from pathlib import Path
from valorant_analysis.decision_contracts import validate_case

base = Path("examples/decision-cases")
case = json.loads((base / "case.synthetic.json").read_text(encoding="utf-8"))
context = json.loads((base / "context.synthetic.json").read_text(encoding="utf-8"))
result = validate_case(case, context["state"], context["packets"], context["participants"])
assert result["judgments"]["synthetic-blocked-blame"]["status"] == "BLOCKED"
assert result["judgments"]["synthetic-conditional"]["status"] == "SUPPORTED_WITHIN_SCOPE"
assert result["report_statement_count"] == 5
assert result["coaching_acceptance"] == "NOT_ASSESSED"
print(json.dumps(result, ensure_ascii=False, indent=2))
```

继续用同一内存输入复现稳定的文本渲染：

```python
from valorant_analysis.contracts import canonical_sha256
from valorant_analysis.decision_report import render_case_report

record = {
    "schema_version": "valorant-decision-revision.v1",
    "case": case,
    "validation": result,
    "input_fingerprint": canonical_sha256(case),
    "external_publication": False,
}
markdown = render_case_report(record)
assert markdown == render_case_report(record)
print(markdown)
```

这只是纯函数的合成机械输入，不能伪装为真实 run 的已验证收据。真实运行使用
`write_case_report`，让运行时重新核验实际登记的案例和证据。合成固定输出的 SHA256
保存在 `tests/test_decision_report.py`，用于检测布局或映射漂移，不提供公开报告质量范本。

预期行为是五条映射可用于受控渲染，依赖未知前提的强判断保持阻断。
输出中的 `SUPPORTED_WITHIN_SCOPE` 仅表示这些机械检查允许该字段组合，
不是对文字真实性、战术有效性或教学作用的认证。

预期报告若由测试生成，只比较渲染是否稳定、限定语是否保留及 source/time/evidence ID
是否可解析，不将其保存为真实复盘或报告质量范本。临时输出仅写项目忽略的
`work/vod-runs/`。一个局部案例也不能替代完整整场报告；真实输入仍需实际媒体证据、
适用范围检查，以及绑定最终修订的单独内容审查记录。
