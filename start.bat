@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "APP_HOST=127.0.0.1"
set "APP_PORT=8000"

set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py -3.12"

%PY% -c "import json, urllib.request; opener=urllib.request.build_opener(urllib.request.ProxyHandler({})); resp=opener.open('http://127.0.0.1:8000/api/health', timeout=2); data=json.loads(resp.read().decode('utf-8')); raise SystemExit(0 if resp.status==200 and data.get('status')=='ok' else 1)" >nul 2>&1
if %ERRORLEVEL%==0 goto OPEN_8000

%PY% -c "import socket; s=socket.socket(); s.settimeout(1); rc=s.connect_ex(('127.0.0.1', 8000)); s.close(); raise SystemExit(0 if rc==0 else 1)" >nul 2>&1
if %ERRORLEVEL%==0 goto TRY_8001
goto START_SERVER

:OPEN_8000
echo [INFO] 服务已在 http://127.0.0.1:8000 运行，正在打开浏览器...
start "" "http://127.0.0.1:8000"
exit /b 0

:TRY_8001
echo [WARN] 端口 8000 已被其他进程占用，自动切换至端口 8001...
set "APP_PORT=8001"
%PY% -c "import json, urllib.request; opener=urllib.request.build_opener(urllib.request.ProxyHandler({})); resp=opener.open('http://127.0.0.1:8001/api/health', timeout=2); data=json.loads(resp.read().decode('utf-8')); raise SystemExit(0 if resp.status==200 and data.get('status')=='ok' else 1)" >nul 2>&1
if %ERRORLEVEL%==0 goto OPEN_8001
goto START_SERVER

:OPEN_8001
echo [INFO] 服务已在 http://127.0.0.1:8001 运行，正在打开浏览器...
start "" "http://127.0.0.1:8001"
exit /b 0

:START_SERVER
echo [INFO] 正在启动金融数据治理与数据安全合规助手 (http://%APP_HOST%:%APP_PORT%)...
echo [INFO] 服务就绪后将自动打开浏览器，关闭本窗口即停止服务。
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "$wc = New-Object System.Net.WebClient; $wc.Proxy = $null; for ($i = 0; $i -lt 40; $i++) { Start-Sleep -Milliseconds 500; try { $res = $wc.DownloadString('http://%APP_HOST%:%APP_PORT%/api/health'); if ($res -match 'status') { Start-Process 'http://%APP_HOST%:%APP_PORT%'; break } } catch {} }"
%PY% -m uvicorn backend.main:app --host %APP_HOST% --port %APP_PORT%
if errorlevel 1 (
    echo.
    echo [ERROR] 服务启动失败，请检查 Python 环境或 .env 配置。
    pause
)
endlocal