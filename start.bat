@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv313\Scripts\python.exe" (
  echo Run install.bat first to create the project environment.
  pause
  exit /b 1
)
set "FIRECRAWL_LOCAL=true"
set "FIRECRAWL_BASE_URL=http://127.0.0.1:3002"
set "LEADGEN_ROOT=%~dp0"
echo Checking Firecrawl Local on http://127.0.0.1:3002...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$exe=Join-Path $env:LOCALAPPDATA 'firecrawl-local\firecrawl-local.exe'; $out=Join-Path $env:LEADGEN_ROOT 'outputs'; New-Item -ItemType Directory -Path $out -Force | Out-Null; $listener=Get-NetTCPConnection -LocalPort 3002 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if(-not $listener -and (Test-Path -LiteralPath $exe)){$started=Start-Process -FilePath $exe -ArgumentList @('serve','--host','127.0.0.1','--port','3002') -WindowStyle Hidden -PassThru; $listenerPid=$started.Id}else{$listenerPid=$listener.OwningProcess}; if($listenerPid){Set-Content -LiteralPath (Join-Path $out 'firecrawl.pid') -Value $listenerPid -NoNewline}; for($i=0;$i -lt 20;$i++){try{$r=Invoke-RestMethod 'http://127.0.0.1:3002/health' -TimeoutSec 2; if($r.engine -ne 'firecrawl-local'){throw 'Port 3002 is not Firecrawl Local.'}; Write-Host ('Firecrawl Local ready: '+($r | ConvertTo-Json -Compress)); exit 0}catch{Start-Sleep -Seconds 1}}; if(Test-Path -LiteralPath $exe){Write-Warning 'Firecrawl Local did not become ready. Leadgen will start with its built-in crawler fallback.'}else{Write-Warning 'Firecrawl Local is not installed. Leadgen will use its built-in crawler fallback.'}; exit 1"
if errorlevel 1 (
  set "FIRECRAWL_LOCAL=false"
  echo Firecrawl Local unavailable. Leadgen will use its built-in crawler fallback.
)
echo LeadGen AI: http://localhost:8005
echo Use stop.bat to stop the Leadgen and Firecrawl processes before restarting.
echo Keep this window open. Codex is not required.
".venv313\Scripts\python.exe" run.py
if errorlevel 1 pause
