@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "APP_HOST=127.0.0.1"
set "APP_PORT=8000"

:: Check if this service is already running on port 8000 (/api/health)
python -c "import json, urllib.request; opener=urllib.request.build_opener(urllib.request.ProxyHandler({})); resp=opener.open('http://127.0.0.1:8000/api/health', timeout=2); data=json.loads(resp.read().decode('utf-8')); raise SystemExit(0 if resp.status==200 and data.get('status')=='ok' else 1)" >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [INFO] 服务已在 http://127.0.0.1:8000 运行，正在打开浏览器...
    start "" "http://127.0.0.1:8000"
    exit /b 0
)

:: Check if port 8000 is occupied by another process; if so, fall back to 8001
python -c "import socket; s=socket.socket(); s.settimeout(1); rc=s.connect_ex(('127.0.0.1', 8000)); s.close(); raise SystemExit(0 if rc==0 else 1)" >nul 2>&1
if %ERRORLEVEL%==0 (
    echo [WARN] 端口 8000 已被其他进程占用，自动切换至端口 8001...
    set "APP_PORT=8001"
    python -c "import json, urllib.request; opener=urllib.request.build_opener(urllib.request.ProxyHandler({})); resp=opener.open('http://127.0.0.1:8001/api/health', timeout=2); data=json.loads(resp.read().decode('utf-8')); raise SystemExit(0 if resp.status==200 and data.get('status')=='ok' else 1)" >nul 2>&1
    if %ERRORLEVEL%==0 (
        echo [INFO] 服务已在 http://127.0.0.1:8001 运行，正在打开浏览器...
        start "" "http://127.0.0.1:8001"
        exit /b 0
    )
)

echo [INFO] 正在启动金融数据治理与数据安全合规助手 (http://%APP_HOST%:%APP_PORT%)...
start "" /b cmd /c "timeout /t 2 /nobreak >nul && start http://%APP_HOST%:%APP_PORT%"
python -m uvicorn backend.main:app --host %APP_HOST% --port %APP_PORT%

endlocal
