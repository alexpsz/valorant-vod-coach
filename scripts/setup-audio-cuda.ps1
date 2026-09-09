[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$prepRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$prepCpu = Join-Path $prepRoot '.tools/audio-runtime'
$prepCuda = Join-Path $prepRoot '.tools/audio-cuda'
if (-not (Test-Path "$prepCpu/Scripts/python.exe")) { throw 'Set up the locked CPU runtime first.' }
& "$prepCpu/Scripts/python.exe" -m venv $prepCuda
if ($LASTEXITCODE) { throw 'CUDA environment creation failed.' }
# Only Torch and torchaudio are overlaid. Existing locked packages are read from
# the CPU environment; never mutate the CPU or the external MTSE environment.
& "$prepCuda/Scripts/python.exe" -m pip install --ignore-installed --no-deps torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128 --cache-dir "$prepRoot/work/vod-runs/runtime-download-cache"
if ($LASTEXITCODE) { throw 'Official CUDA wheel installation failed.' }
Set-Content -LiteralPath "$prepCuda/Lib/site-packages/prep_cpu_dependencies.pth" -Value "$prepCpu/Lib/site-packages" -Encoding ascii
& "$prepCuda/Scripts/python.exe" -c 'import torch; print(torch.__version__, torch.cuda.is_available()); assert torch.cuda.is_available()'
if ($LASTEXITCODE) { throw 'CUDA runtime probe failed; do not change the preparation configuration.' }
Write-Output 'CUDA runtime installed. Run a bounded actual audio test before changing prep.local.json.'
