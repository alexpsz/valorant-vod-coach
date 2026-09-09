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
