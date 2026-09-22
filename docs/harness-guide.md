# 使用订阅版 Agent 完成复盘

主入口仍是准备器完成页的「复制分析提示词」。在 Codex、Antigravity、Claude Code
或其他支持本地工具的助手中打开本项目，粘贴并提交即可。各工具的自动 Skill 发现
方式可能不同，所以提示词显式指出统一的 AGENTS.md、Skill 和冻结资料，不依赖厂商
专用的隐藏设置。这里列出的是预期兼容入口，不是已经在各商业产品上完成质量实测。

助手必须能够读取本地文件、运行 Python/FFmpeg、实际查看图片；分析声音还需要实际
可用且经过核查的音频证据路径。只有文件路径或文字工具输出，不能算已查看媒体。
本地命令缺失时返回具体 HOLD；不要自动安装工具、调用云服务或伪造分析。

## 统一开始命令

在实际项目目录执行，路径作为字面参数安全传入：

```text
python -m valorant_analysis start --handoff <绝对交接路径> --harness generic
```

`--harness` 可以记录 `codex`、`antigravity`、`claude-code` 或 `generic`。它仅说明
执行宿主，不改变事实合同、提示词或采样标准，也不证明该宿主具备某项能力。
只有明确选择小范围分析时才添加 `--scope case-review`。配对输入默认仍是完整配对
复盘；不要为了降低工具负担悄悄缩成单案例。

命令校验冻结交接并返回 `run_path`。之后所有该修订的分析笔记、证据包及报告放在
该 run 的目录中。旧 handoff 的 `NOT_STARTED` 是准备完成时的历史状态，不能改写；
新 run 记录实际执行。已有修订保留。中断后读取 `status` 和 `check` 再继续同一 run，
若源/规则已变则新建 run，不手动修补旧校验值。

```text
python -m valorant_analysis status --run <analysis-run.json>
python -m valorant_analysis check --run <analysis-run.json>
```

## 媒体工具与证据包

按 Skill 的 `references/media-runtime.md` 使用仓库命令：

| 要解决的问题 | 命令脚本 | 证据限度 |
|---|---|---|
| 全局定位、回合和候选发现 | `build_coarse_index.py` | 1 FPS 定位图；助手仍需逐节点分批检查 |
| 判断前因后果、普通战术窗口 | `extract_dense_evidence.py`，4 FPS | 不保证逐原生帧动作顺序 |
| 更密集的短动作过程 | `extract_dense_evidence.py`，8 FPS | 仍不能直接判定急停/开枪先后 |
| 必要的亚秒动作验证 | `extract_evidence.py` | 限定短窗的实际原生帧与独立 PTS 校验 |

取帧前使用 `probe_media.py` 得到完整媒体流与源身份，显式指定视频流。
4/8 FPS 请求中的 `max_width: null` 可保留源尺寸；默认最大宽度 1280，JPEG quality 2。
HUD 看不清时可用原尺寸/PNG 重新提取新窗口，不以模型猜测补字。所有结果带实际
时间和 hash。工具只输出媒体证据，不会识别回合、判断失误或完成战术分析。

普通配对关键窗仍至少从触发前 15 秒看到结果后 10 秒，并延伸至完整因果阶段；
单视角明确缩小的 daily-review 可从前 12 秒到后 5 秒开始。CLI 的单窗资源上限
不是战术窗口上限：更长阶段应分成有重叠的有界窗口并保留全部覆盖，不能省略前因。

取帧后在 run 下写一个 packet request，再注册：

```json
{
  "packet_id": "pov-r07-contact",
  "source_id": "从冻结交接读取的 source_id",
  "window_ms": [100000, 130000],
  "source_manifest_path": "探测生成的 source-manifest.json 绝对路径",
  "track_map_path": "探测生成的 track-map.json 绝对路径",
  "ledger_paths": ["dense-event-windows.jsonl 绝对路径"],
  "gaps": []
}
```

```text
python -m valorant_analysis packet --run <analysis-run.json> --request <packet-request.json>
```

返回的图片清单包含统一证据 ID、实际源毫秒、路径、hash、采样层级和已知缺口。
真正打开这些图片再写观察。可选 `claims` 使用 `claim_id/status/kind/source_id/window_ms/
evidence_ids/statement`；`INFERRED` 另附 `alternative`。类型由 `contracts.py` 约束。
无法结构化证明的语义仍要保留不确定性。没有 claims 的证据包不会被当成已完成分析。

新取帧记录包含生成脚本、工具文件、源和抽取配置的身份；注册证据时会核验这些身份。
历史记录缺少生成身份时默认暂停，不会用当前版本替旧产物背书。如确需登记历史线索，
在 packet request 中明确添加 `"allow_legacy_evidence": true`；这种证据只支持
`UNVERIFIED` 记录，仍需重新提取后才能用于已观察事实或有依据的推断。

## 配对阶段和内容审查

第一视角判断完成后，将当前全部已审查 POV `packet_ids` 和实际 `judgment` 写入 JSON：

```text
python -m valorant_analysis freeze-pov --run <analysis-run.json> --assessment <pov-assessment.json>
python -m valorant_analysis open-replay --run <analysis-run.json>
```

只有冻结 POV 后才通过共用工具开放 replay 证据。两路录像分别索引和语义对齐。
先前已看过回放或配对报告时，开始 run 使用 `--replay-exposed` 如实披露。
之后补看的 POV 不会重新伪装成盲评；初次冻结记录保持不变。

个人/团队各格式共用一份事实记录。对最终实际修订进行事实、战术、教学三项内容审查。
审查 JSON 指定 `reviewer`、`artifact_paths`，以及 `decisions` 中的
`factual_consistency`、`tactical_validity`、`teaching_usefulness`，各项含 `status`
（PASS/REVISE/UNVERIFIED）和 `findings`。记录谁审查，不能把模型自审说成独立或人工验收。

```text
python -m valorant_analysis content-review --run <analysis-run.json> --review <content-review.json>
python -m valorant_analysis check --run <analysis-run.json>
```

`check` 的 PASS 只表示它检查的来源、引用、阶段与修订一致性。完整配对交付还要
通过 Skill 的内容与导出合同；本命令不颁发 `LOCAL_READY` 或发布权限。

## 怎样比较不同宿主的结果

使用同一冻结输入、工具/规则版本和已核实证据；各自保存 run。比较可见事实、时间
引用、信息边界、关键不确定性、可行替代及训练依据。措辞和案例排列可以不同。
重要分歧回到原证据检查，不能把更多模型同意或相同 JSON 结构当成事实正确。

## 从案例到主动补证

新的案例层在已有 run 和单来源 packet 上工作；不另建来源时钟或绕过 POV 冻结。
先读 [决策案例合同](design/decision-case-contract.md)，把真实登记的证据引用、身份、
决策截止、玩家信息、条件替代与未证前提写成案例。未知项允许存在，只限制依赖它的判断。
普通窗口用4 FPS，需要更细动作定位时用8 FPS；首发先后、停枪等亚秒机制需要原生证据。
120张图在60 FPS原生素材中约覆盖2秒，在8 FPS采样中约覆盖15秒，不能混淆数量与速率。

```text
python -m valorant_analysis case-submit --run <analysis-run.json> --case <case.json>
python -m valorant_analysis case-check --run <analysis-run.json>
```

当缺少的前后文可能改变建议时，提出可回答的问题。单一观察核验可以独立请求；
无需为了工具编造两个假设。示例结构中的ID和窗口须替换为本次真实案例与来源：

```json
{
  "request_id": "verify-contact",
  "case_id": "registered-case",
  "event_id": "registered-event",
  "source_id": "registered-pov-source",
  "window_ms": [100000, 102000],
  "modality": "VISUAL",
  "sampling": "NATIVE",
  "question": "这两次可见动作的先后是否足以支持当前判断？",
  "purpose": "VERIFY_OBSERVATION",
  "observation_ids": [],
  "explanation_ids": [],
  "page_size": 24
}
```

```text
python -m valorant_analysis evidence-request --run <analysis-run.json> --request <question.json>
python -m valorant_analysis evidence-execute --run <analysis-run.json> --request-id verify-contact --stream 0
python -m valorant_analysis evidence-status --run <analysis-run.json> --request-id verify-contact
python -m valorant_analysis evidence-page --run <analysis-run.json> --request <page-request.json>
```

页请求含 `request_id`、`page_size`、`cursor`；第一页 cursor 为0，后续使用返回的
`next_cursor` 与 `snapshot_sha256`。输出包括实际PTS、源时间、尺寸及缺口。
真正打开这些图像后，通过 `evidence-result` 写 `VIEW_DECLARATION`，绑定返回的
`page_id`，分别记录 `viewed`、`readable`、实际 `reviewer` 和 `reason`。
返回路径只证明元数据已交付，不能代替图像查看。原生单事件最多5秒、单run总计30秒；
分页、重命名请求均不重置预算。全局1 FPS定位仍按原有索引流程执行。
本地执行器当前支持图像补证；没有实现的音频补证返回具体HOLD，不能从图像推断无人报点。

根据补证提交新的case修订，绑定上一修订hash；`freeze-pov` 同时固定初始案例快照。
回放中的隐藏信息用于核查世界状态，不能回填成玩家决策时已知的信息；
即便是同一POV，决策之后才出现的内容也不属于当时输入。工具不是宿主文件访问沙箱，
已见回放或未来材料必须披露，严格的独立评估需要独立上下文和受控材料交付。
停止时用 `case-stop` 保留原因与未解决依赖，不因预算耗尽补写结论。

```text
python -m valorant_analysis case-report --run <analysis-run.json> --case-id <case-id>
```

该命令从当前案例生成可审查的局部报告，保留源/时间/证据引用和重要不确定性。
它不替代整场覆盖、团队综合及完整交付。内容审查须列明当前全部 `checked_case_ids`；
案例或正文修订变化后，旧审查不再代表当前修订。

## 用自己的资料复现流程

公开仓库提供程序、通用执行合同、提示词和检查规则。它不附带也不依赖维护者的私人
项目记忆、录像、音频标注、分析内容或内部报告样板。新用户提交自己的冻结资料，
即可使用同样的入口；通用 `AGENTS.md` 是工具的执行说明，不是维护者的个人工作记录。
所有本次分析产物仍写入忽略的 `work/vod-runs/`；现有忽略规则继续适用。

要比较质量，应控制视频/回放版本、音频标注、规则与提示词版本、宿主实际媒体能力、
材料曝光和补证预算。参考 [评估工具说明](design/decision-evaluation.md) 用本地
`python -m valorant_analysis.evaluation` 冻结输入、准备各宿主相同任务、导入实际结果
与评分。区分原始证据、纠正观察、纠正关联、固定判断后的表达，并统计严重错误、
有效覆盖和缺失结果。私有测试内容不进入公共示例。纯合成测试只验证程序行为。

同版本流程的目标是可比较的事实依据、解释与教学价值，不保证不同模型逐字一致。
模型名称、JSON通过和多数同意均不是教练质量证明；未运行的宿主或未有人评的结果
明确保留未评估状态。API是同一案例工具的另一执行入口，按
[API配置说明](api-setup.md) 单独批准确切发送计划；手动流程不需要API密钥。
