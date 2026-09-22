# 可选本地音频处理

不需要声音分析时，在准备器选择跳过声音即可。音频功能需要额外下载依赖及模型；安装完成后使用本地模型目录运行。

## 安装独立环境

在项目目录使用 Python 3.12：

```powershell
.\scripts\setup-audio.ps1 -Python python -CreateEnvironment -InstallPackages -AllowPackageDownload
```

这会安装依赖到 `.tools/audio-runtime`，不会下载模型。依赖锁定文件面向 Windows CPU 环境，不代表 GPU 性能保证。

## 下载并配置模型

1. 下载 [faster-whisper large-v3](https://huggingface.co/Systran/faster-whisper-large-v3) 的完整 CTranslate2 模型目录。可用 Hugging Face CLI，示例：

   ```powershell
   .\.tools\audio-runtime\Scripts\hf.exe download Systran/faster-whisper-large-v3 --local-dir .tools/models/faster-whisper-large-v3
   ```

2. 在 [Community-1 官方模型页](https://huggingface.co/pyannote/speaker-diarization-community-1)接受访问条件，在本机完成 Hugging Face 登录，再运行：

   ```powershell
   .\.tools\audio-runtime\Scripts\hf.exe auth login
   .\scripts\get-community-model.ps1
   ```

3. 复制 `config/prep.example.json` 为 `config/prep.local.json`，将解释器、ASR 模型、Community-1 模型路径改成你本机的实际绝对路径。默认使用 `cpu`、`int8`。
4. 启动：

   ```powershell
   .\.tools\audio-runtime\Scripts\python.exe -X utf8 -m valorant_prep serve --open
   ```

不要提交本地配置、访问令牌、模型、转写或声纹。声音身份自动匹配是候选推断，需要核对；缺少或跳过音频不代表没有交流。

## 人工确认与相似声音匹配

在声音页面确认某段由某位玩家单独说话，并选作本场相似声音参考后，系统使用这段
声音的特征寻找该玩家的其他候选片段。自动分组中包含其他玩家，不会取消这段
人工参考；系统逐段比较，不把整组片段直接归给一个人。

有效参考仍需要可用的声音特征、完整来源、符合参考时长的单人片段，以及没有相互
矛盾或已撤销的确认。仅确认本段或未选作参考的历史标注不会被自动扩大用途。
界面会列明片段自身未能参与匹配的原因。相似候选经过相似度与竞争差值筛选，仍需
核查，不表示已经人工确认，也不代表已知预测准确率。

旧草稿在新版本读取时会重算声音匹配视图，不要求重跑转写或重新标注；下一次保存
会保留新版匹配结果。已经冻结的交接提交保持原样，需要新结果时重新提交资料。
