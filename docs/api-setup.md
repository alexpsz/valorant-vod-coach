# 可选 API 配置与共享执行

完整复盘的首要入口仍是准备器完成页的「复制分析提示词」：在 Codex、Antigravity、
Claude Code 或其他具备实际本地文件、命令、图片能力的助手中提交，按
[Harness 指南](harness-guide.md) 使用仓库里的工具和合同。声音分析还需要实际可用、
经核查的音频证据路径。主流程不需要 API 密钥；宿主或订阅名称不代表已经具备能力。

API 是可选适配器，供你使用自己的录像、回放和音频标注。它与人工 Harness 共享
来源、案例、信息边界和内容审查规则。当前有两条明确区分的入口：

| 入口 | 用途 | 不代表什么 |
| --- | --- | --- |
| `decision-api-prepare` / `decision-api-execute` | 在已有共享 run 中批准一个图像/文字步骤，登记一个案例、补证请求或停止记录 | 不自动取证、不解锁回放、不完成整场报告 |
| `api-prepare` / `api-run` | 旧的独立 POV 单案例实验，本地取帧后调用案例生成与模型复核 | 不满足完整配对复盘，也不等于独立人工验收 |

公开仓库交付可复用的工具、数据合同、提示词和检查规则。内部报告、报告质量样板、
本地录像、音频、标注、分析记录及其衍生内容不作为公开示例。纯合成测试只验证机制；
使用同一版本流程仍需能力合格的模型和足够证据，才能比较实际报告质量。

## 配置自己的模型

复制 `config/analysis.example.json` 为已被忽略的 `config/analysis.local.json`，填写
实际安装或账号可用的模型 ID。占位模型不是推荐或已验收模型。配置根字段是
`schema_version: valorant-analysis-config.v1` 和 `profiles` 数组。

每个 profile 有 `id`、`label`、`provider`、`endpoint`、`model`、`deployment`、
`api_key_env` 和 `capabilities.declared`。密钥值放在当前运行进程可读的本地环境变量；
配置只记录变量名。浏览器不保存、不接收密钥。准备器调用 API 时，在启动它之前设置
环境变量。无密钥的本机 Ollama 可用 `api_key_env: null`。

| provider | 本项目适配的请求形式 |
| --- | --- |
| `openai_responses` | Responses 多图与 JSON Schema 输出 |
| `openai_chat` | Chat Completions 多图与 JSON Schema 输出；兼容端点必须实际接受这些参数 |
| `gemini` | generateContent 内联图像与 JSON 输出 schema |
| `anthropic` | Messages 内联图像与 JSON 输出 schema |
| `ollama` | `/api/chat` 图像与 schema；本地执行另查 `/api/show` |

使用所选服务实际提供的 endpoint；本机 Ollama 示例为 `http://127.0.0.1:11434`。
云部署标记 `deployment: cloud`，本地部署标记 `local`。声明
`text/image/multi_image/json_schema: true`，当前适配的 `audio/video: false`。
模型不支持所需能力或输出格式时返回 HOLD，不丢图、降为文字聊天或静默更换模型。
模型别名返回其他精确 ID 时，用 `allowed_response_models` 明确允许实际返回值。

任一适配器都需要通过自身部署的协议检查；国内或自建兼容端点同样适用。供应商的
“兼容”“视觉”“Omni”声明不是本项目完成音视频理解的证据。自定义文件上传和音频
协议不在当前路径内。实际模型/配置无法核实时记 `CONFIG_UNVERIFIED`。

## 先做独立协议检查

```text
python -m valorant_analysis api-profiles
python -m valorant_analysis api-probe --profile <配置ID>
```

`api-probe` 是明确的网络操作：发送两张随机颜色的合成图片，检查图片顺序和要求的
JSON 输出，不发送你的录像。云端 probe 需要额外 `--allow-cloud`，可能计费；本地
Ollama probe 包含模型元数据检查。准备器中也可单独触发这个测试。

成功记录有效期七天，绑定 profile 与适配代码；模型、地址或适配代码变化后需重测。
它只表示接口级多图/JSON 行为通过。没有预装“教练质量已通过”的模型，协议 PASS、
声明能力和合成测试都不代表真实对局理解或战术合格。Probe 的授权不替代后续素材传输
批准，后续执行也不会自动补跑 probe。

## 在已有 run 中执行一个步骤

先按 [Harness 指南](harness-guide.md) 验证自己的冻结交接、执行 `start`，保留返回的
`run_path`。用仓库媒体工具提取并注册真实证据；密集因果窗口使用明确的 4/8 FPS，
亚秒问题使用有界原生帧。按共享流程返回证据页并实际检查可读性。需要回放时先冻结
POV 判断，再通过 runtime 开放回放。API 准备不会代做这些步骤。

在该 run 的忽略目录中保存请求 JSON，填入本次明确选择的注册 ID：

```json
{
  "profile_id": "local-vision",
  "case_ids": [],
  "image_refs": [{"packet_id": "自己的证据包ID", "evidence_id": "自己的图像ID"}],
  "instruction": "根据选定证据提出一个有依据的案例、补证问题或有范围的停止记录。保留未知信息。",
  "max_output_tokens": 4096
}
```

```text
python -m valorant_analysis decision-api-prepare --run <analysis-run.json> --request <本地请求JSON>
```

准备仅做本地工作，返回 `step_id`、`plan_sha256` 以及 `plan.json`、`payload.json`、
`wire-payload.json` 路径。逐项查看具体 endpoint、模型、部署、选定图像、已有案例文字、
完整规范化消息、实际提供商 JSON 和调用预算。`wire-payload.json` 包含 base64 图像。
Plan 的本地图片路径用于检查，不作为附件路径自动发给服务。

选定的自由文字原样发送，并不自动去除私人信息或秘密。即使没有自动附加转写、报告或
本地文件，调用者也可能把它们写进 instruction 或案例文字；批准前应按实际 payload
检查。画面本身也可能含昵称和聊天。所有这些本地产物留在忽略的 run 目录中。

确实批准该内容后，使用准备返回的 `plan_sha256`。它是实际 `plan.json` 文件的
SHA256；也可在 PowerShell 独立核对，统一为返回值使用的小写：

```powershell
(Get-FileHash -LiteralPath '<plan.json的绝对路径>' -Algorithm SHA256).Hash.ToLowerInvariant()
```

确认后执行：

```text
python -m valorant_analysis decision-api-execute --run <analysis-run.json> --step-id <返回的step_id> --plan-sha256 <返回的plan_sha256> --approve-transfer
```

云部署还必须显式添加 `--allow-cloud`。默认 `approve_transfer=False`、
`allow_cloud=False`；缺少批准时零发送。源/证据、run、选定案例、profile、实现代码
或计划/请求内容变化后，旧批准不能继续使用。每次实际 HTTP 前和应用输出前都会重查。
每个步骤最多调用一次 `generate`。
本地 Ollama 在 `/api/chat` 前额外请求一次 `/api/show`，因此最多两次 HTTP；计划和
执行记录把这次元数据调用单独计数。本机地址不能独自证明没有远程推理。

步骤上限为 24 张图、合计 6,000,000 字节、最多 8 个既有案例、8192 个输出 token
（默认 4096）、16 MiB 请求与 4 MiB 响应；每个 run 最多准备 16 步。这些是工程预算，
不是完整因果覆盖或报告质量阈值。不会静默丢图或缩窗；明确分页并保留全部必要覆盖。

模型只能返回 `case`、`request`、`stop` 之一，输出通过共享 `decision_runtime`
校验后才登记。新观察只能引用这次实际选发的图像；携带旧记录不等于重新看过原图。
请求、停止和既有案例修订只能指向选定 `case_ids`。声明决策前信息范围时，整页图像
和选定旧案例都要符合该源与决策截止时间，不能只引用早期帧却忽略已经发送的后续信息。
补证请求由操作者检查后单独调用媒体工具，不让模型自动执行 shell、取帧或解锁回放。
`STEP_APPLIED` 只表示该动作已登记，`coaching_acceptance` 仍是 `NOT_ASSESSED`。

同一 run 的准备/执行共用写锁。一旦步骤写入 attempt，不能再次发送同一步骤；提供商
明确拒绝或输出无效也不会自动重试。在飞或结果未知的步骤会阻止该 run 继续准备/执行，
不能靠新计划绕过。保留记录并核对本地 `step.json`、回复记录及提供商收据/用量；当前
没有自动对账或重发命令。不要把未知结果改成失败，或在工作进程仍可能运行时删除锁。
停止不能撤回已经发送的内容和费用。详细状态、字段和审查边界见
[桥接设计合同](design/decision-api.md)。

## 声音与完整报告的边界

共享 API 桥接目前只传选定静态图片和文字，不上传原视频、音频、声纹参考或转写，
不具备连续视频输入、ASR、说话人分离或命名归属链。音频补证请求返回
`HOLD_AUDIO_EVIDENCE_UNIMPLEMENTED`；图片不能证明发言内容或“没有报点”。准备器的
独立本地音频路径是否可用，要看实际时间校准、可听性、标注范围和身份依据，不能由
provider 的音视频宣传代替。缺少后续素材时也不能写成已观察训练效果。

模型提供有证据的解释和补证问题；完整报告仍按同一 Skill 生成个人/团队所需内容和
可解析的证据映射，对最终修订分别审查事实一致性、战术有效性和教学用途。程序检查
PASS 不能替代这些内容评审。诊断质量问题时分别记录输入不足、工具关联错误、模型
推理错误和报告表达损失，不把所有失败混成一个分数。

报告的训练行动用稳定 `training_action_id` 关联已审查案例、适用条件、练习剂量、
可观察的成功动作和停止/升级规则。后续用自己的新录像按“符合条件的机会”记录和评价，
保留每次机会的依据、成功、误用或未知，避免只用击杀或胜负当分母。按
[训练跟踪合同](design/decision-evaluation.md#subsequent-training-opportunities)，
将 before/after/control、适用条件、真实/合成材料及审查者分开。没有未来素材时是
`NOT_ASSESSED`；后续成功也不能直接归因为报告建议。

训练 tracker 属于 `valorant_analysis.evaluation`。先按该合同准备自己的冻结评价
suite，再在本地 `records` 中记录 match/player/action/period、材料与审查者来源、
适用/资格规则、证据引用和机会汇总。可选 `opportunities` 明细使每次机会可核查；使用
明细时还须提供记录级 `observable_metrics` 与 `stop_condition` 文本。每项明细包含
`opportunity_id/source_id/window_ms/evidence_reference/observed_metrics`，以及布尔值或
字符串 `UNKNOWN` 的 `eligible/success/misapplication`。资格不适用或未知时，后两项
保持 `UNKNOWN`。汇总数必须匹配明细；重复机会被拒绝，未知观察单独保留，不能计作失败。

```text
python -m valorant_analysis.evaluation training --frozen <自己的frozen.json> --records <自己的本地训练JSON> --output <work/vod-runs/自己的目录/training.json>
python -m valorant_analysis.evaluation evaluate --frozen <同一frozen.json> --training <导入后的training.json> --output <work/vod-runs/自己的目录/evaluation.json>
```

这里的冻结 suite 是评价合同，不是 API 桥接另建的分析 run。现有报告动作与后续证据由
操作者明确关联和审查，不是自动解析报告或自动生成行为标注。旧的仅汇总记录仍可导入，
其缺失性为 `UNKNOWN_AGGREGATE_ONLY`。没有 REAL 后续记录时为 `NOT_ASSESSED`；有
REAL 记录也只得到描述性的 `DESCRIPTIVE_ONLY`，`causal_training_effect` 始终保持
`NOT_ASSESSED`。

## 保留的独立单案例实验

准备器完成页的「API 单案例实验」及下列 CLI 继续提供原有的小范围 POV 路线。它会
另建案例 run，复用冻结准备资料，显式选择视频流和窗口，本地取帧后生成案例与模型
复核，并可打开本地 HTML。不要把它当作上述共享 run 单步命令的别名。

```text
python -m valorant_analysis api-prepare --handoff <冻结交接路径> --profile <配置ID> --start-ms 100000 --end-ms 115000 --stream 0 --fps 4
python -m valorant_analysis api-run --run <该实验返回的analysis-run.json> --plan-sha256 <返回的plan_sha256> --approve-images-and-context
```

此旧接口使用它自己返回的规范化计划摘要，与共享桥接的 `plan.json` 文件 hash 不同；
两条路线的批准值不能互换。

云执行同样另加 `--allow-cloud`。旧实验窗口最长 30 秒，最多 120 张图、图片合计
15 MB；每次模型请求上限 32 MiB，最多两次 generation（草稿和内容复核），每次
4096 个输出 token。默认本地模式的 Ollama 每次 generation 另有一次元数据 HTTP 检查。
当前不估计无法核实的金额，也不自动重试或静默裁切。`NEEDS_REVIEW` 保留待修订或
补窗问题；模型复核不等于独立教练或人工验收。

报告、图片、模型回复与请求指纹都留在忽略目录。测试可用合成媒体和 fake transport，
但这些测试不证明真实付费接口已连通、真实对局质量或训练效果。任何 `LOCAL_READY`
或内部检查状态都不授予外部发布权限，保持 `external_publication: false`。
