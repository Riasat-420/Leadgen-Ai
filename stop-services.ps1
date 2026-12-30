$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$outputDir = Join-Path $root 'outputs'

function Get-ListenerPid([int]$port) {
    foreach ($line in (netstat -ano -p tcp)) {
        if ($line -match '^\s*TCP\s+\S+:(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$' -and [int]$Matches[1] -eq $port) {
            return [int]$Matches[2]
        }
    }
    return 0
}

function Stop-LeadgenService([int]$port, [string]$healthUrl, [string]$identity, [string]$pidFile) {
    $listenerPid = Get-ListenerPid $port
    if (-not $listenerPid) {
        Write-Host "$identity is already stopped."
        return
    }

    $owned = $false
    $process = Get-Process -Id $listenerPid -ErrorAction SilentlyContinue
    $expected = if ($port -eq 3002) { 'firecrawl-local' } else { 'python' }
    if ($process.ProcessName -eq $expected -and (Test-Path -LiteralPath $pidFile)) {
        try { $owned = [int](Get-Content -LiteralPath $pidFile -Raw).Trim() -eq $listenerPid } catch { }
    }
    if (-not $owned) {
        try {
            $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
            $owned = $health.service -eq $identity -or $health.engine -eq $identity
        } catch { }
    }
    if (-not $owned) {
        Write-Warning "Port $port belongs to another or unidentified process (PID $listenerPid); leaving it untouched."
        return
    }

    try {
        Stop-Process -Id $listenerPid -Force -ErrorAction Stop
        Write-Host "Stopped $identity (PID $listenerPid)."
        if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue }
    } catch {
        Write-Warning "Could not stop $identity (PID $listenerPid). Run stop.bat as administrator if it is elevated."
    }
}

Stop-LeadgenService 8005 'http://127.0.0.1:8005/api/health' 'LeadGen AI' (Join-Path $outputDir 'leadgen.pid')
Stop-LeadgenService 3002 'http://127.0.0.1:3002/health' 'firecrawl-local' (Join-Path $outputDir 'firecrawl.pid')
