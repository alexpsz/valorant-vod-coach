[CmdletBinding()]
param([string]$Revision = '3533c8cf8e369892e6b79ff1bf80f7b0286a54ee')
$ErrorActionPreference = 'Stop'
$prepProject = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$prepPython = Join-Path $prepProject '.tools\audio-runtime\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $prepPython)) { throw 'Create the isolated audio environment first.' }
Write-Output 'Downloads Community-1 from the official Hugging Face repository using existing local credentials.'
Write-Output 'The signed-in account must already have accepted the official model access terms. No terms are accepted by this script.'
$modelDirectory = Join-Path $prepProject '.tools\models\community-1'
$downloadCache = Join-Path $prepProject '.tools\model-download-cache'
$env:HF_XET_CACHE = Join-Path $prepProject 'work\vod-runs\model-acquisition\xet-cache'
$downloadCode = 'from huggingface_hub import snapshot_download; import sys; print(snapshot_download("pyannote/speaker-diarization-community-1",revision=sys.argv[1],local_dir=sys.argv[2],cache_dir=sys.argv[3],allow_patterns=["config.yaml","segmentation/*","embedding/*","plda/*"]))'
& $prepPython -X utf8 -c $downloadCode $Revision $modelDirectory $downloadCache
if ($LASTEXITCODE -ne 0) { throw 'Model download failed. Check official access and local Hugging Face sign-in; no model readiness is claimed.' }
Write-Output ('Local model directory: ' + $modelDirectory)
Write-Output 'Set diarization_model_path in config/prep.local.json to this directory and restart the local preparation service.'
