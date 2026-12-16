# VALORANT VOD Coach

**无畏契约 AI 录像复盘助手**

在本地网页整理比赛录像和可选语音资料，再将生成的提示词交给能访问本项目、读取画面并运行本地工具的 AI 助手，完成赛后复盘。

当前以手动交接为主：网页负责资料准备，外部 AI 工具负责分析。你需要自行准备兼容工具及其额度。另提供可选的 API / Ollama 单案例实验，尚不等同于整场自动复盘。

## 能做什么

- 准备第一视角录像及可选的同场回放，确认地图、英雄、自己和比赛状态。
- 可选地在本地处理语音、校对转写和确认说话人。
- 生成绑定本次资料版本的交接提示词，供 Codex 等具备所需能力的外部 AI 工具使用。
- 通过项目 Skill 引导 AI 生成带录像时间点的案例、决策解释和训练建议；配对深度复盘还包含团队分析。
- Codex、Antigravity、Claude Code 等具备实际本地工具能力的助手共用取帧、证据和执行检查；4/8 FPS 关键窗口已有仓库命令。

报告深度取决于素材、工具能力与实际检查范围。模型可能误判，请结合原录像核对。

## 本地部署（Windows）

安装 [Python 3.12](https://www.python.org/downloads/) 和 [FFmpeg/ffprobe](https://ffmpeg.org/download.html)，将命令加入 PATH。在 PowerShell 中运行：

```powershell
git clone https://github.com/alexpsz/valorant-vod-coach.git
cd valorant-vod-coach
python -m valorant_prep doctor
python -X utf8 -m valorant_prep serve --open
```

页面默认打开 `http://127.0.0.1:8765`。保持终端运行；按 Ctrl+C 停止。网页准备器本身不需要额外 Python 包。也可下载仓库 ZIP，解压后在项目目录运行后两条命令。

首次使用可选择“暂不处理声音”，先完成资料准备与交接。需要语音转写和说话人处理时，按[可选音频安装说明](docs/audio-setup.md)安装独立环境与模型。

## 需要什么材料

- **必需**：自己的第一视角录像，以及可使用的外部 AI 工具。
- **可选**：同场全局回放、麦克风/队内语音音轨、希望重点复盘的问题。
- 在页面确认地图、英雄和自己；不确定的内容可以保留未知。

原始录像保存在项目目录之外。准备器只登记位置，不修改或复制原录像。

## 如何分析，报告在哪里

1. 在网页选择录像，确认比赛资料；按需准备和校对声音。
2. 提交资料，在完成页复制提示词。
3. 在外部 AI 工具中打开本项目，将提示词粘贴到任务里并开始分析。工具必须能读取画面及本地文件、执行媒体处理；普通聊天网页仅收到路径无法访问录像。
4. 报告写入提示词中的“分析与报告输出目录”，位于本项目的 `work/vod-runs/` 下。以 AI 完成消息提供的具体文件路径为准。

提交资料不代表分析已完成。当前网页不会自动接收外部工具结果；请从 AI 返回的路径打开报告。单视角和配对深度复盘的产物范围不同，完整配对模式要求个人/团队文档及离线 HTML 等产物，但必须由外部工具实际生成并检查。

手动交接详见[跨工具使用说明](docs/harness-guide.md)。需要直接调用自己的模型时，按[API 配置说明](docs/api-setup.md)配置，在完成页展开「API 单案例实验」；先在本地准备画面，再确认发送范围，报告在本地页面查看。模型支持与复盘质量需分别验证，尚未声称各商业工具给出相同质量的结果。

共享分析运行时支持带来源与时间引用的决策案例、按疑问补证、原生帧分页及案例报告。
不同宿主遵循同一信息边界和内容审查流程；API步骤复用这些工具。公开仓库提供通用
程序与合同，用户使用自己的录像、回放和音频标注；维护者的个人项目记忆、私人分析
与内部报告不是依赖或公开样板。跨宿主质量可用[本地评估工具](docs/design/decision-evaluation.md)
比较，工程测试通过不代表教练质量已验证。

资料准备在本地进行；外部 AI 工具可能向其模型服务发送画面或文字，取决于你的选择、授权和工具设置。不要在公开 Issues 中上传原声、完整转写、私人报告或含个人路径的日志。

## 许可

本仓库代码以 [MIT 许可](LICENSE) 发布。可选音频功能下载的模型和依赖各有自己的条款，不随本仓库授权：

- [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1)：CC BY 4.0，下载前须在 Hugging Face 接受访问条件；再分发或发表结果时按其要求署名。
- [faster-whisper large-v3](https://huggingface.co/Systran/faster-whisper-large-v3)：MIT。
- pyannote.audio、faster-whisper、PyTorch 等 Python 依赖按各自的许可使用。

打包或再分发前请重新核对这些条款。

非 Riot Games 官方项目，未声称获得其认可。仅用于赛后复盘。
