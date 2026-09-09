[CmdletBinding()]
param(
    [string]$Python = 'python',
    [switch]$CreateEnvironment,
    [switch]$InstallPackages,
    [string]$Wheelhouse,
    [switch]$AllowPackageDownload
)
$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$runtimeRoot = Join-Path $projectRoot '.tools\audio-runtime'
$runtimePython = Join-Path $runtimeRoot 'Scripts\python.exe'
$uvCommand = Get-Command uv -ErrorAction SilentlyContinue
$uvCache = Join-Path $projectRoot '.tools\uv-cache'
$auditRoot = Join-Path $projectRoot ('work\vod-runs\audio-runtime-setup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
if (-not $CreateEnvironment -and -not $InstallPackages) {
    Write-Output ('Isolated runtime target: ' + $runtimePython)
    Write-Output ('Runtime exists: ' + (Test-Path -LiteralPath $runtimePython))
    Write-Output 'Use -CreateEnvironment to create the isolated venv; -InstallPackages requires a wheelhouse or explicit -AllowPackageDownload. No model download is performed.'
    exit 0
}
New-Item -ItemType Directory -Force -Path $auditRoot | Out-Null
if ($CreateEnvironment -and -not (Test-Path -LiteralPath $runtimePython)) {
    if ($uvCommand) { & $uvCommand.Source --cache-dir $uvCache venv --python $Python $runtimeRoot }
    else { & $Python -m venv $runtimeRoot }
    if ($LASTEXITCODE -ne 0) { throw 'Isolated venv creation failed.' }
}
if (-not (Test-Path -LiteralPath $runtimePython)) { throw 'Isolated audio runtime is missing. Use -CreateEnvironment first.' }
if ($InstallPackages) {
    $requirements = Join-Path $projectRoot 'requirements-audio-lock.txt'
    if (-not (Test-Path -LiteralPath $requirements)) { $requirements = Join-Path $projectRoot 'requirements-audio.txt' }
    if ($uvCommand) { $pipArguments = @('--cache-dir', $uvCache, 'pip', 'install', '--python', $runtimePython, '--requirement', $requirements) }
    else { $pipArguments = @('-m', 'pip', 'install', '--disable-pip-version-check', '--requirement', $requirements) }
    if ($Wheelhouse) {
        $resolvedWheels = (Resolve-Path -LiteralPath $Wheelhouse).Path
        $pipArguments += @('--no-index', '--find-links', $resolvedWheels)
    } elseif (-not $AllowPackageDownload) {
        throw 'Package download is disabled. Supply -Wheelhouse or explicitly authorize -AllowPackageDownload.'
    }
    $env:PIP_CACHE_DIR = Join-Path $auditRoot 'pip-cache'
    $installCommand = if ($uvCommand) { $uvCommand.Source } else { $runtimePython }
    & $installCommand @pipArguments 2>&1 | Tee-Object -FilePath (Join-Path $auditRoot 'install.log')
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed; existing NeMo environment was not modified.' }
    if ($uvCommand) { & $uvCommand.Source --cache-dir $uvCache pip check --python $runtimePython 2>&1 | Tee-Object -FilePath (Join-Path $auditRoot 'pip-check.txt') }
    else { & $runtimePython -m pip check 2>&1 | Tee-Object -FilePath (Join-Path $auditRoot 'pip-check.txt') }
    if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed.' }
    if ($uvCommand) { & $uvCommand.Source --cache-dir $uvCache pip freeze --python $runtimePython | Set-Content -LiteralPath (Join-Path $auditRoot 'resolved-requirements.txt') -Encoding utf8 }
    else { & $runtimePython -m pip freeze | Set-Content -LiteralPath (Join-Path $auditRoot 'resolved-requirements.txt') -Encoding utf8 }
}
Write-Output ('Python: ' + $runtimePython)
Write-Output ('Setup record: ' + $auditRoot)
Write-Output 'Installed packages do not prove ASR, diarization, voice identity, or GPU inference readiness. Configure explicit local model directories and run authorized offline smoke tests.'
