[CmdletBinding()]
param([int]$Port = 8765, [string]$Python, [switch]$NoBrowser, [switch]$Foreground)
$ErrorActionPreference = 'Stop'
$prepProject = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $Python) {
    $prepPython = Join-Path $prepProject '.tools\audio-runtime\Scripts\python.exe'
    if (Test-Path -LiteralPath $prepPython) { $Python = $prepPython }
    elseif (Get-Command python -ErrorAction SilentlyContinue) { $Python = (Get-Command python).Source }
    else { throw 'Python 3.11+ is required. Pass -Python with the full interpreter path.' }
}
$prepArguments = @('-X', 'utf8', '-m', 'valorant_prep', 'serve', '--port', $Port)
if (-not $NoBrowser) { $prepArguments += '--open' }
if (-not $Foreground) {
    $prepUrl = "http://127.0.0.1:$Port"
    try {
        $prepExisting = Invoke-RestMethod "$prepUrl/api/session" -TimeoutSec 3
    } catch { $prepExisting = $null }
    if ($prepExisting -and $prepExisting.project_root -eq $prepProject) {
        Write-Output "Preparation service is already running: $prepUrl"
        if (-not $NoBrowser) { Start-Process $prepUrl }
        return
    }
    $prepLogs = Join-Path $prepProject 'work/vod-runs/prep-service'
    New-Item -ItemType Directory -Force -Path $prepLogs | Out-Null
    $prepStamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $prepProcess = Start-Process -FilePath $Python -ArgumentList $prepArguments -WorkingDirectory $prepProject -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $prepLogs "$prepStamp.stdout.log") -RedirectStandardError (Join-Path $prepLogs "$prepStamp.stderr.log")
    for ($prepTry = 0; $prepTry -lt 30; $prepTry++) {
        Start-Sleep -Milliseconds 300
        try { $prepReady = Invoke-RestMethod "$prepUrl/api/session" -TimeoutSec 2 } catch { $prepReady = $null }
        if ($prepReady -and $prepReady.project_root -eq $prepProject) {
            @{ pid = $prepProcess.Id; url = $prepUrl; started_at = $prepStamp; log_directory = $prepLogs } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $prepLogs 'latest.json') -Encoding utf8
            Write-Output "Preparation service is running in the background: $prepUrl"
            return
        }
        if ($prepProcess.HasExited) { throw "Preparation service exited. See $prepLogs/$prepStamp.stderr.log" }
    }
    throw "Preparation service did not become ready. See logs in $prepLogs"
}
Push-Location $prepProject
try { & $Python @prepArguments; exit $LASTEXITCODE }
finally { Pop-Location }
