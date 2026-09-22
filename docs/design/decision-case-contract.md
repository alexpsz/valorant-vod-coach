# 决策案例合同与可复现输出

`valorant-decision-case.v1` 把一个决策点的观察、信息、条件选项和判断保存为可追溯的修订。`valorant_analysis.decision_contracts.validate_case` 检查引用、来源、时间和依赖；`decision_runtime.submit_case` 将修订绑定到冻结交接及已登记证据。模型负责解释已获支持的观察、提出会改变判断的补证问题，并如实登记看过与未看过的材料。

手动把提示词交给 Codex、Antigravity 或 Claude Code 是主要入口。API 应调用同一个 runtime。宿主相同字段、证据和规则版本的固定记录可以生成相同报告；不同模型不保证给出相同判断，也不因此获得相同教练质量。

本合同不改变完整配对复盘的整场索引、覆盖、笔记及内容审查责任。一个案例不证明重复习惯，一个案例页面不能替代整场报告。公开仓库只维护通用工具、合同、说明和明确标注的合成机械测试；真实录像、音频标注、内部报告和任何真实分析衍生物不属于公开样板。

## 三种边界

| 边界 | 记录 | 能检查的内容 | 不能由检查证明的内容 |
|---|---|---|---|
| 输入与取证 | 已登记 packet、source、actual PTS、evidence ID、生成配置及哈希 | 来源与文件关联、范围、版本一致性 | 图像是否真显示该事实，模型是否看懂 |
| 推理 | observations、identities、relations、information、premises、options、judgments | 信息截止、关系链和所需前提、条件式区间计算 | 意图、全局最优策略、反事实胜负、责任归属是否合理 |
| 表达 | report_mapping 与对应判断原文、导出修订及哈希 | 正文未丢失映射的条件与原句，文件未覆盖 | 战术解释是否正确、训练是否有效、私人语句是否适宜分享 |

`PASS` 和 `SUPPORTED_WITHIN_SCOPE` 是程序状态；语义检查仍为 `REQUIRES_CONTENT_REVIEW`，教练质量为 `NOT_ASSESSED`。把错误定位到输入不足、工具关联、模型推理或报告表达，能决定下一步该补材料、修关联、改解释还是改文字。不要把所有失败归为模型能力，也不要以结构通过替代真实质量评估。

## 案例记录

必需字段与当前函数接口见 [decision_contracts.py](../../valorant_analysis/decision_contracts.py)。公开 [SYNTHETIC 机械案例](../../examples/decision-cases/) 展示可运行结构；它没有真实图像、比赛、观看或教练质量标签。

- 案例身份：`case_id`、正整数 `revision`、`previous_revision_sha256`、`revision_reason`、`event_id`、`round_id`。
- 决策时点：焦点 POV `source_id`、稳定 `subject_id`、`decision_ms`。
- 解释版本与暴露：`interpretation_version` 和 `exposure`。真实运行应记录模型、提示词及规则指纹；无法观察有效模型配置时用 `CONFIG_UNVERIFIED`，不能虚构。
- `identities`：在一个来源和有效窗口内，对稳定参与者的身份记录。`CONFIRMED` 需要独立的命名复核声明；推定身份不会自动变成直接观察事实。
- `observations`：来源、窗口、主体/身份引用、事件/回合、声明类型、`OBSERVED/INFERRED/UNVERIFIED`、证据引用。证据实际 PTS 必须落在观察的左闭右开窗口内。
- `information`：焦点 POV 渠道可得信息与到达区间。它不表示玩家已注意、理解或形成意图。
- `premises`：带来源和有效期的 `KNOWN/UNKNOWN/CONFLICTED` 前提及支持观察；可用 `premise_ids` 表示上游依赖，不允许环。
- `options`：候选动作、条件、前提与可选时间区间计算。`TIME_POSSIBLE` 只表示时间边界允许，不能证明路线安全或原任务可放弃。
- `judgments`：`DECISION/EXECUTION/OUTCOME/TRAINING` 分开，声明支持、反证、前提、信息、选项和关系引用，保留范围与其他解释。
- `report_mapping`：正文陈述 ID、判断 ID 列表、精确原文。`text` 必须等于引用判断的 `statement` 按换行连接，不允许借映射加重归责或丢失条件。

`scenario_kind: SYNTHETIC` 是机械示例的显式标记。真实案例不能由这个标记获得证据资格。未知字段不会自动成为报告内容。

## 身份、事件关系与分段时间分别确认

“同一人”“同一事件”“时间对应成立”是三个不同结论。一个确认字段不能代替另外两项。

每个关系保留 `anchors`、`segments` 和 `observation_links`。只有 `CONFIRMED` 关系可以支持跨来源已支持判断；冲突关系不能伪装成确认。

1. 每段用自己的 `left_source_id/right_source_id`、`left_window_ms/right_window_ms`、`error_ms`。确认段声明 `mapping_kind: LINEAR_WITHIN_SEGMENT` 及复核内容，并要求 `discontinuity: false`。同一关系的分段方向一致、双时钟非重叠；跳转或变速断点应拆开。这里检查的是声明的数值与结构，是否确实没有断点仍需检查材料。
2. 每个确认段至少有两种独立强锚点，例如回合比分和目标状态。锚点指向确切的左右观察，窗口经映射及误差后应相容。不能把同一观察或相同证据改名，算作两个独立锚点。身份、回合和事件冲突需保留并解决。
3. `observation_links` 每项包含 `link_id`、`segment_id`、`left_observation_id`、`right_observation_id`、`relationship` 和 `review`。`SAME_EVENT` 允许事件内不同主体与不同时间；`SAME_SUBJECT_EVENT` 还要求主体一致。声明仍需有明确复核者和发现，程序不识别事件画面。
4. 跨源判断的确切支持观察及反证必须通过其引用关系形成连通的观察链。仅落在一个确认时间段内、却没有链接到被评价观察，不足以通过。
5. 时间先后单独检查。不能由“同一事件”推出先后；不确定窗口重叠时保留未知。跨来源先后还须考虑其实际链接分段和映射误差。

## 玩家截止与依赖传播

已知可得信息只能来自焦点 POV，支持观察的全部采样时点与可得区间均不能跨过 `decision_ms`。`DECISION` 判断的支持、反证和前提也必须来自截止前的 POV；把未来或回放资料藏进 option、timing 或上游 premise 不能绕过这个约束。前提的有效窗口必须覆盖决策时点。

未来结果仍可出现在独立的 `OUTCOME` 判断中；它不能倒灌到当时的选择评价。完整 POV 本身也包含未来，不能仅凭先 POV 后 replay 声称盲评。`DECLARED_PREDECISION_CONTEXT`、`PRIOR_EXPOSURE_RECONSTRUCTION`、`AUDIT_ONLY_EXPOSURE_UNKNOWN` 保留实际暴露声明；runtime 不是宿主文件访问沙箱。

未知前提只阻断它所影响的判断，无关观察仍可输出。明确的条件推论可列 `conditional_premise_ids`，同时要求 `strength: CONDITIONAL`、`conditions` 出现在 `statement` 内。冲突前提不能借条件式声明消失。报告保留相邻条件与未决项，受阻判断的指控原文不会被当作结论发布。

## 支援、留守与时间计算

`STRONG MISSED_SUPPORT` 需要已知的六类前提：信息可得、原任务可释放、路线风险、可用资源、该动作的机会窗口、到达时间。还需要具备 `TIME_POSSIBLE` 的候选和支持到达区间。没有正面击杀不证明没有贡献，可能在守侧翼也不证明实际贡献。

候选的 `timing` 用焦点 POV 时钟记录：

```text
arrival = information_ms + preparation_ms + travel_or_effect_ms
slack = opportunity_end_ms - arrival
```

各量都是证据支持的整数毫秒闭区间，绑定到对应同名前提的 `interval_ms`。`arrival_time.interval_ms` 应等于到达区间和。`slack_ms` 按区间最坏/最好边界计算；`TIME_IMPOSSIBLE` 要求最大余量小于零，`TIME_POSSIBLE` 要求最小余量非负。没有依据的反应时间不能写成默认常数。

机会结束由候选动作定义；最后一次击杀不自动等于所有支援价值的结束。时间允许仍要检查原任务、路线和资源；当前窗口赶不上也不能裁决更早的站位。`REASONABLE_HOLD` 要求原任务、威胁或目标以及资源前提；`CONTRIBUTION` 要求实际作用与任务/目标，不能用 `POSSIBLE_ROLE` 代替。

## 精细动作与音频

`TEMPORAL_ORDER/FIRST_SHOT/STOP_SHOT/TARGET_SWITCH/POST_KILL_RESET/MECHANICS` 是需要原生证据的枚举类型。将 `requires_native_timing` 写成 `false` 不能豁免要求；顺序字段也不得绕过机制检查。程序无法彻底识别把精细动作伪装成一般文字的情况，内容审查必须同时检查原句的实际含义。

图像引用不能核实 `AUDIBLE_CONTENT` 或 `NO_CALLOUT`。采样点也不能证明整个区间 `NO_VISIBLE_EVENT`。工具能力或覆盖不足时保留对应阻断原因，而不是补写“没人报点”“没有动作”。

## 确定性报告接口

```python
from valorant_analysis.decision_report import render_case_report, write_case_report

# 纯展示：record 为 submit_case 的返回值或已验证的 revision JSON。
markdown = render_case_report(record)

# 实际导出入口：路径位于用户项目忽略的 work/vod-runs 内。
result = write_case_report(run_path, case_id, project_root=project_root)
```

`render_case_report(case_record) -> str` 不读文件或联网，输出 UTF-8/LF 的中文 Markdown。它检查案例内容指纹、精确正文映射及展示边界；它不能认证调用者自行构造的 validation 声明，也不能自行重验媒体。真实运行应使用 `write_case_report`。

`write_case_report(run_path, case_id, project_root=None) -> dict` 持有当前 run 的写锁，重新核验 run、案例链、冻结交接与证据依赖，然后读取最新已登记修订。输出保存为：

```text
<run-directory>/decision-runtime/reports/<case-id>/report-r0001/report.md
<run-directory>/decision-runtime/reports/<case-id>/report-r0001/manifest.json
```

同一案例再次导出使用新的 `report-rNNNN` 目录，不覆盖旧文件。失败的部分目录保留供诊断，没有完整 manifest 就不是完成的报告。返回 `REPORT_WRITTEN`、报告与 manifest 路径/哈希、`case_revision`、`report_revision`、`case_sha256`（案例落盘文件哈希）、`input_fingerprint`（案例内容规范哈希）。manifest 还绑定 `renderer_sha256`（实际渲染器代码）和 `report_contract_sha256`（本文件）。安装缺少本合同文件时返回 `HOLD_REPORT_CONTRACT_UNAVAILABLE`，不生成无合同绑定的导出。manifest 没有本地来源路径。

报告展示局面、玩家信息边界、决策/执行/结果/训练、条件替代、未决问题以及来源/时间/证据附录。只渲染受控字段；私人笔记、原始转录、工具路径、reviewer 原文及未映射指控不自动导出。可见文本按纯文本转义，路径形态字符串拒绝输出。自然语言中的私人信息无法靠路径检查穷尽识别，实际分享仍需针对当前报告的内容/隐私审查。

模型应在训练判断原文写清触发条件、练习动作、可观察指标、剂量和停止/升级条件。单个事件的训练是实践实验。渲染器不凭空生成任务，也不把额外训练字段当作补写事实的渠道。

内容审查应绑定当前 `case_sha256`、报告哈希及 manifest 哈希，分别评价事实一致性、战术解释和教学用途。修改案例或报告/布局规则后须重新导出并审查；旧报告仍可追溯，但不能代表新修订已审查。只有报告规则变化不要求重新取证或重跑分析。保持 `external_publication: false`；文件可读、可校验并不授权公开发布。

## 必要机械反例

[合同测试](../../tests/test_decision_contracts.py) 覆盖确切观察链接、锚点复用、分段冲突、信息截止、传递前提、条件支援和原生机制门。[报告测试](../../tests/test_decision_report.py) 覆盖正文偷加事实、删去条件、受阻指控、未来信息、私人字段/路径、活动 HTML、案例篡改及不覆盖导出。用现有 runtime 测试验证向后兼容；这些测试不使用真实录像，不提供真实教练质量证据。
